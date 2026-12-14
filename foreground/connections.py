"""Connections: an address and a token entered once, for any widget to use through ctx.connection().

A connection lives under "connections:" in foreground.yaml and is edited on the settings page.
Its secret fields are never sent to a page.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable
from datetime import date, datetime, timedelta

# Module level so tests can replace it.
opener = urllib.request.urlopen

TIMEOUT_SECONDS = 5
MAX_IMAGE_BYTES = 8 * 1024 * 1024  # a camera picture larger than this is refused
HOME_ASSISTANT_PORT = 8123
MQTT_PORT = 1883
ZERO_LENGTH_MINUTES = 30  # an event that ends when it starts, or before, is given this long


def base_url(address: str, default_port: int) -> str | None:
    """"host", "host:port" or a full http(s) address as scheme://host[:port]. None when empty; ValueError when bad."""
    address = (address or "").strip()
    bare = "://" not in address  # decided before the slashes go, so "http://" is not read as a host
    address = address.rstrip("/")
    if not address:
        return None
    try:
        parts = urllib.parse.urlsplit("http://" + address if bare else address)
        port = parts.port
    except ValueError:
        raise ValueError(f"'{address}' is not an address") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"'{address}' is not an address")
    host = parts.netloc
    if bare and port is None:
        host += f":{default_port}"
    return f"{parts.scheme}://{host}"


def _moment(value: object) -> tuple[datetime, bool] | None:
    """(time with a zone, is a whole day) from Home Assistant's {"dateTime"}, {"date"} or bare text."""
    if isinstance(value, dict):
        value = value.get("dateTime") or value.get("date")
    if not isinstance(value, str):
        return None
    try:
        if "T" not in value:
            day = date.fromisoformat(value)
            return datetime(day.year, day.month, day.day).astimezone(), True  # midnight where the server is (TZ)
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.astimezone()), False


class HomeAssistant:
    """Home Assistant's REST API with a long-lived access token."""

    def __init__(self, url: str, token: str):
        self.url = url
        self.token = token

    def get(self, path: str, params: dict | None = None):
        """The JSON answer to GET <address><path>. Raises on anything else."""
        base = base_url(self.url, HOME_ASSISTANT_PORT)
        if base is None:
            raise ValueError("Home Assistant has no address")
        address = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        ask = urllib.request.Request(address, headers={"Authorization": f"Bearer {self.token}"})
        with opener(ask, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))

    def _ask(self, path: str, body: dict | None = None) -> urllib.request.Request:
        base = base_url(self.url, HOME_ASSISTANT_PORT)
        if base is None:
            raise ValueError("Home Assistant has no address")
        headers = {"Authorization": f"Bearer {self.token}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        return urllib.request.Request(base + path, data=data, headers=headers, method="POST" if body is not None else "GET")

    def render(self, template: str) -> str:
        """Home Assistant's rendering of a template (POST /api/template), as text. Raises on a failure."""
        with opener(self._ask("/api/template", {"template": template}), timeout=TIMEOUT_SECONDS) as response:
            return response.read().decode("utf-8")

    def image(self, entity_id: str) -> tuple[bytes, str]:
        """A camera's current picture (GET /api/camera_proxy/<entity>) as (bytes, content type). Raises on a failure."""
        ask = self._ask("/api/camera_proxy/" + urllib.parse.quote(str(entity_id), safe=""))
        with opener(ask, timeout=TIMEOUT_SECONDS) as response:
            kind = str(response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            body = response.read(MAX_IMAGE_BYTES + 1)
        if not kind.startswith("image/"):
            raise ValueError(f"{entity_id}: the answer is not a picture ({kind or 'no type'})")
        if len(body) > MAX_IMAGE_BYTES:
            raise ValueError(f"{entity_id}: the picture is larger than {MAX_IMAGE_BYTES // 1048576} MB")
        return body, kind

    def ping(self) -> bool:
        """True when Home Assistant answers and accepts the token. Raises otherwise."""
        self.get("/api/")
        return True

    def state(self, entity_id: str) -> dict | None:
        """One entity as Home Assistant describes it ({"state", "attributes", ...}). None when it does not exist."""
        try:
            answer = self.get("/api/states/" + urllib.parse.quote(str(entity_id), safe=""))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        return answer if isinstance(answer, dict) else None

    def entities(self, domain: str) -> list[dict]:
        """The entities of one domain ("calendar"), each {"id", "name"}, by id. For pickers on the settings page."""
        answer = self.get("/api/states")
        if not isinstance(answer, list):
            raise ValueError("the answer is not a list of entities")
        found = []
        for item in answer:
            entity_id = item.get("entity_id") if isinstance(item, dict) else None
            if not isinstance(entity_id, str) or not entity_id.startswith(domain + "."):
                continue
            attributes = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
            name = attributes.get("friendly_name")
            found.append({"id": entity_id, "name": name if isinstance(name, str) and name.strip() else entity_id})
        return sorted(found, key=lambda entity: entity["id"])

    def calendar_events(self, entity_id: str, start: datetime, end: datetime) -> list[dict]:
        """A calendar's events between two times, each {"title", "start", "end", "all_day"} with zoned ISO times."""
        answer = self.get(
            "/api/calendars/" + urllib.parse.quote(str(entity_id), safe=""),
            {"start": start.isoformat(), "end": end.isoformat()},
        )
        if not isinstance(answer, list):
            raise ValueError(f"{entity_id}: the answer is not a list of events")
        events = []
        for item in answer:
            if not isinstance(item, dict):
                continue
            begins, ends = _moment(item.get("start")), _moment(item.get("end"))
            if begins is None or ends is None:
                continue
            first, last = begins[0], ends[0]
            if last <= first:
                last = first + timedelta(minutes=ZERO_LENGTH_MINUTES)
            title = item.get("summary")
            events.append({
                "title": title if isinstance(title, str) else "",
                "start": first.isoformat(), "end": last.isoformat(), "all_day": begins[1],
            })
        return events


class Mqtt:
    """An MQTT broker: where it is and how to sign in. Widgets keep their own client; this one only tests."""

    def __init__(self, url: str, user: str = "", password: str = "", prefix: str = ""):
        base = base_url(url, MQTT_PORT)
        if base is None:
            raise ValueError("The broker has no address")
        parts = urllib.parse.urlsplit(base)
        self.host, self.port = parts.hostname, parts.port or MQTT_PORT
        self.user = user or None
        self.password = password or None
        self.prefix = (prefix or "homeassistant").strip().strip("/") or "homeassistant"

    def ping(self) -> bool:
        """True when the broker answers and accepts the sign-in. Raises otherwise."""
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            raise RuntimeError("The paho-mqtt package is not installed") from None
        import threading

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="foreground-test")
        if self.user:
            client.username_pw_set(self.user, self.password)
        answered, answer = threading.Event(), {}

        def connected(c, userdata, flags, reason_code, properties=None):
            answer["code"] = reason_code
            answered.set()

        client.on_connect = connected
        try:
            client.connect(self.host, self.port, keepalive=10)
            client.loop_start()
            answered.wait(TIMEOUT_SECONDS)
        except OSError as exc:
            raise ConnectionError(f"Could not reach {self.host}:{self.port} ({exc.strerror or exc})") from None
        finally:
            try:
                client.disconnect()
                client.loop_stop()
            except Exception:
                pass
        code = answer.get("code")
        if code is None:
            raise ConnectionError(f"{self.host}:{self.port} did not answer as an MQTT broker")
        if getattr(code, "is_failure", False):
            raise PermissionError(f"The broker refused the sign-in: {code}")
        return True


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    help: str = ""
    secret: bool = False
    required: bool = True


@dataclass(frozen=True)
class Kind:
    name: str
    fields: tuple[Field, ...]
    client: type
    default_port: int
    # Settings a connection keeps besides its text fields (the receiver's input names), and their parser:
    # (raw connection, problems, where) -> the usable ones. They are not passed to the client.
    extra_keys: tuple[str, ...] = ()
    parse_extras: Callable[[dict, list, str], dict] | None = None


from .roku import PORT as ROKU_PORT, Roku  # noqa: E402
from .yamaha import EXTRA_KEYS as YAMAHA_EXTRAS, PORT as YAMAHA_PORT, Yamaha, parse_inputs  # noqa: E402

CONNECTIONS: dict[str, Kind] = {
    "home_assistant": Kind(
        name="Home Assistant",
        fields=(
            Field("url", "Address", "For example 192.168.1.10 or https://ha.example.com. Port 8123 is assumed."),
            Field("token", "Long-lived access token", "Home Assistant: your profile, Security, Long-lived access tokens.", secret=True),
        ),
        client=HomeAssistant,
        default_port=HOME_ASSISTANT_PORT,
    ),
    "mqtt": Kind(
        name="MQTT broker",
        fields=(
            Field("url", "Address", "The broker's host, such as 192.168.1.10. Port 1883 is assumed; add :port for another."),
            Field("user", "User", "Leave empty when the broker needs no sign-in.", required=False),
            Field("password", "Password", "", secret=True, required=False),
            Field("prefix", "Discovery prefix", "Where Home Assistant's MQTT discovery lives. Empty means homeassistant.", required=False),
        ),
        client=Mqtt,
        default_port=MQTT_PORT,
    ),
    "yamaha": Kind(
        name="Yamaha receiver",
        fields=(
            Field("url", "Address", "The receiver's IP address, such as 192.168.1.20. Its controls then show on the control page."),
        ),
        client=Yamaha,
        default_port=YAMAHA_PORT,
        extra_keys=YAMAHA_EXTRAS,
        parse_extras=parse_inputs,
    ),
    "roku": Kind(
        name="Roku TV",
        fields=(
            Field("url", "Address", "The TV's IP address, such as 192.168.1.40 (on the TV: Settings, Network, About). Its controls then show on the control page."),
        ),
        client=Roku,
        default_port=ROKU_PORT,
    ),
}

# Connections that are devices with live controls in the right-hand column of the control page, in that order.
DEVICES: tuple[str, ...] = ("yamaha", "roku")


def parse(raw: object, problems: list[str]) -> dict[str, dict]:
    """The usable connections of a foreground.yaml "connections:" value. Never raises: problems are collected."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        problems.append("connections: must be a mapping")
        return {}
    found: dict[str, dict] = {}
    for name, value in raw.items():
        kind = CONNECTIONS.get(name) if isinstance(name, str) else None
        if kind is None:
            problems.append(f"connections: unknown connection '{name}'")
            continue
        if not isinstance(value, dict):
            problems.append(f"connections: {name}: must be a mapping")
            continue
        fields, sound = {}, True
        for field in kind.fields:
            text = value.get(field.key)
            if text is None:
                text = ""
            if not isinstance(text, str):
                problems.append(f"connections: {name}: '{field.key}' must be text")
                sound = False
                continue
            fields[field.key] = text.strip()
        if sound:
            try:
                base_url(fields.get("url", ""), kind.default_port)
            except ValueError as exc:
                problems.append(f"connections: {name}: {exc}")
                sound = False
        if sound:
            if kind.parse_extras is not None:
                fields.update(kind.parse_extras(value, problems, f"connections: {name}"))   # a bad one is left out
            found[name] = fields
    return found


def build(name: str, fields: dict | None):
    """A client for a connection, or None when it is unknown or not fully filled in."""
    kind = CONNECTIONS.get(name)
    if kind is None or not fields or not all(fields.get(field.key) for field in kind.fields if field.required):
        return None
    return kind.client(**{field.key: fields.get(field.key) or "" for field in kind.fields})


def explain(exc: Exception) -> str:
    """A failure in words for the settings page."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return "The token was refused."
        return f"It answered with an error ({exc.code}). Is this the right address?"
    if isinstance(exc, urllib.error.URLError):
        return f"Could not reach it: {exc.reason}"
    if isinstance(exc, (ConnectionError, PermissionError)) and exc.args:
        return str(exc.args[0])
    if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError)):
        return "Something answered, but not as expected. Is this the right address?"
    return str(exc) or type(exc).__name__
