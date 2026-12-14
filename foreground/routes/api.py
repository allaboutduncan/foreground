"""JSON API: state, events from outside devices, the live stream, control and focus."""
from __future__ import annotations

import hmac
import json
import re
import threading
import uuid

from flask import Blueprint, Response, current_app, jsonify, request

from .. import connections as connection_kinds
from .. import pi as pi_fan
from .. import sleep as sleep_times
from ..config import APPEARANCE_INFO, APPEARANCES, THEME_INFO, THEME_SWATCHES, THEMES, parse_config, read_raw, write_raw

bp = Blueprint("api", __name__, url_prefix="/api")

PING_SECONDS = 15
MODES = ("grid", "fullscreen", "off")
_save_lock = threading.Lock()


def _fg():
    return current_app.extensions["foreground"]


def _error(status: int, message: str):
    return jsonify({"error": message}), status


def _instance_from_body():
    """The ok instance named in the JSON body, or None."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return None
    instance = _fg().registry.instances.get(body.get("instance_id"))
    if instance is None or instance.status != "ok":
        return None
    return instance


@bp.get("/state")
def state():
    fg = _fg()
    registry = fg.registry
    fg.arbiter.tick()
    fg.sleep.tick()

    def control(instance):
        manifest = registry.manifests.get(instance.widget_id)
        if instance.status != "ok" or manifest is None or manifest.control is None:
            return None
        return {"label": manifest.control.label}

    return jsonify(
        {
            "theme": registry.config.theme,
            "appearance": registry.config.appearance,
            "grid": {"columns": registry.config.columns, "rows": registry.config.rows},
            "instances": [
                {
                    "instance_id": i.instance_id,
                    "widget_id": i.widget_id,
                    "name": i.name,
                    "placed": i.placed,
                    "col": i.col,
                    "row": i.row,
                    "width": i.width,
                    "height": i.height,
                    "priority": i.priority,
                    "status": i.status,
                    "error": i.error,
                    "control": control(i),   # the control page shows the widget's own panel under its row
                }
                for i in registry.instances.values()
            ],
            "focus": fg.arbiter.snapshot(),
            "sleep": fg.sleep.snapshot(),
            "problems": list(registry.config.problems),
            # Devices set up on the settings page: each gets a panel beside the widget list on the control page.
            # The Raspberry Pi (temperature and fan) comes last, when there is a temperature to read or a fan to switch.
            "devices": [name for name in connection_kinds.DEVICES if connection_kinds.build(name, registry.config.connections.get(name))]
            + (["pi"] if fg.fan.present() else []),
            "boot_id": fg.boot_id,
        }
    )


@bp.post("/events/<widget_id>")
def post_event(widget_id: str):
    fg = _fg()
    if not fg.event_token:
        return _error(503, "the event API is off because EVENT_TOKEN is not set")
    supplied = request.headers.get("Authorization", "")
    expected = f"Bearer {fg.event_token}"
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        return _error(401, "missing or wrong token")
    if widget_id not in fg.registry.manifests:
        return _error(404, f"unknown widget '{widget_id}'")
    if request.content_length is not None and request.content_length > current_app.config["MAX_CONTENT_LENGTH"]:
        return _error(413, "event body is too large")
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("event"), str) or not body["event"]:
        return _error(400, 'body must be a JSON object with a string "event"')
    data = body.get("data", {})
    if not isinstance(data, dict):
        return _error(400, '"data" must be a JSON object')
    fg.registry.dispatch_event(widget_id, body["event"], data)
    return jsonify({"ok": True}), 202


@bp.get("/stream")
def stream():
    subscription = _fg().bus.subscribe()  # subscribe now so nothing is missed before the first read

    def generate():
        try:
            yield ": connected\n\n"
            while True:
                message = subscription.get(PING_SECONDS)
                if message is None:
                    yield ": ping\n\n"
                    continue
                payload = {"topic": message.topic, "event": message.event, "data": message.data}
                yield f"data: {json.dumps(payload)}\n\n"
        finally:
            subscription.close()

    response = Response(generate(), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    response.call_on_close(subscription.close)
    return response


@bp.post("/control/show")
def control_show():
    instance = _instance_from_body()
    if instance is None:
        return _error(404, "unknown instance")
    _fg().arbiter.pin(instance.instance_id)
    return jsonify({"ok": True})


@bp.post("/control/dismiss")
def control_dismiss():
    _fg().arbiter.dismiss()
    return jsonify({"ok": True})


@bp.post("/control/wake")
def control_wake():
    """Wake the screen until the next sleep time starts."""
    _fg().sleep.wake()
    return jsonify({"ok": True})


@bp.post("/focus/claim")
def focus_claim():
    instance = _instance_from_body()
    if instance is None:
        return _error(404, "unknown instance")
    _fg().registry.claim(instance.widget_id, instance_id=instance.instance_id)
    return jsonify({"ok": True})


@bp.post("/focus/release")
def focus_release():
    instance = _instance_from_body()
    if instance is None:
        return _error(404, "unknown instance")
    _fg().arbiter.release(instance.instance_id)
    return jsonify({"ok": True})


@bp.get("/instances/<instance_id>/settings")
def instance_settings(instance_id: str):
    instance = _fg().registry.instances.get(instance_id)
    if instance is None or instance.status != "ok":
        return _error(404, "unknown instance")
    manifest = _fg().registry.manifests.get(instance.widget_id)
    secret = {key for key, spec in manifest.settings.items() if spec.secret} if manifest else set()
    settings = {key: value for key, value in instance.settings.items() if key not in secret}
    return jsonify({"instance_id": instance.instance_id, "widget_id": instance.widget_id, "settings": settings})


# -- the settings page -------------------------------------------------------


def _settings_view():
    registry = _fg().registry
    config = registry.config
    return {
        "theme": config.theme,
        "appearance": config.appearance,
        "themes": [
            {"id": t, "name": THEME_INFO[t][0], "description": THEME_INFO[t][1], "swatch": THEME_SWATCHES[t]} for t in THEMES
        ],
        "appearances": [{"id": a, "name": APPEARANCE_INFO[a][0], "description": APPEARANCE_INFO[a][1]} for a in APPEARANCES],
        "grid": {"columns": config.columns, "rows": config.rows},
        "widgets": [
            {
                "id": manifest.id,
                "name": manifest.name,
                "multiple": manifest.multiple,
                "setup": {"label": manifest.setup.label, "path": manifest.setup.path} if manifest.setup else None,
                "settings": [
                    {
                        "key": key,
                        "type": spec.type,
                        "default": spec.default,
                        "required": spec.required,
                        "label": spec.label,
                        "help": spec.help,
                        "choices": list(spec.choices),
                        "secret": spec.secret,
                        "format": spec.format,
                    }
                    for key, spec in manifest.settings.items()
                ],
            }
            for manifest in sorted(registry.manifests.values(), key=lambda m: m.name.lower())
        ],
        "entries": list(config.entries),
        "connections": [
            {
                "id": name,
                "name": kind.name,
                "fields": [
                    {
                        "key": field.key,
                        "label": field.label,
                        "help": field.help,
                        "secret": field.secret,
                        "required": field.required,
                        # A secret is never sent to a page: only whether one is stored.
                        "value": "" if field.secret else config.connections.get(name, {}).get(field.key, ""),
                        "set": bool(config.connections.get(name, {}).get(field.key)),
                    }
                    for field in kind.fields
                ],
                # Settings besides the fields (the receiver's input names); None when not set.
                "extras": {key: config.connections.get(name, {}).get(key) for key in kind.extra_keys},
            }
            for name, kind in connection_kinds.CONNECTIONS.items()
        ],
        "sleep": {
            **sleep_times.to_view(config.sleep),
            "shows": [{"id": s, "name": sleep_times.SHOW_INFO[s][0], "description": sleep_times.SHOW_INFO[s][1]} for s in sleep_times.SHOWS],
            "server_time": sleep_times.clock().strftime("%H:%M"),
        },
        "fan": {**pi_fan.to_view(config.fan), "temperature": _fan_temperature(config.fan.unit),
                "safety": round(pi_fan.in_unit(pi_fan.SAFETY_C, config.fan.unit))},
        "problems": list(config.problems),
    }


def _fan_temperature(unit: str) -> float | None:
    celsius = pi_fan.read_temperature()
    return None if celsius is None else round(pi_fan.in_unit(celsius, unit), 1)


def _typed_connection(name: str, sent: object, stored: dict) -> dict | None:
    """One connection's fields from what a page sent, or None if it is malformed.

    A page never holds a secret, so an empty one means "keep what is stored". That holds only while
    the address is unchanged: a new address must come with its own token, or anyone on the network
    could point the connection at their own server and be sent the stored one.
    """
    if not isinstance(sent, dict):
        return None
    kind = connection_kinds.CONNECTIONS[name]
    fields = {}
    for field in kind.fields:
        value = sent.get(field.key, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            return None
        fields[field.key] = value.strip()
    same_address = fields.get("url", "") == str(stored.get("url") or "").strip()
    for field in kind.fields:
        if field.secret and not fields[field.key] and same_address:
            fields[field.key] = str(stored.get(field.key) or "")
    # Other settings: what was sent (null takes one away), else what is stored. Checked with the rest of the file.
    for key in kind.extra_keys:
        value = sent[key] if key in sent else stored.get(key)
        if value is not None:
            fields[key] = value
    return fields


def _raw_entry(item: object) -> dict | None:
    """One widgets: entry for the file from what the settings page sent, or None if it is malformed."""
    if not isinstance(item, dict) or not isinstance(item.get("widget_id"), str) or item.get("mode") not in MODES:
        return None
    settings = item.get("settings", {})
    if not isinstance(settings, dict):
        return None
    entry: dict = {"id": item["widget_id"]}
    if item["mode"] == "off":
        entry["enabled"] = False
    if item["mode"] == "grid":
        entry.update({key: item.get(key) for key in ("col", "row", "width", "height")})
    elif item["mode"] == "off" and item.get("col") is not None and item.get("row") is not None:
        # Remember where a switched-off widget was, so switching it back on puts it there.
        entry.update({key: item.get(key) for key in ("col", "row", "width", "height") if item.get(key) is not None})
    if item.get("priority") is not None:
        entry["priority"] = item["priority"]
    if settings:
        entry["settings"] = settings
    return entry


@bp.get("/settings")
def get_settings():
    return jsonify(_settings_view())


@bp.put("/settings")
def put_settings():
    """Check the layout and settings; if they are sound, write foreground.yaml and apply them at once."""
    fg = _fg()
    registry = fg.registry
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("widgets"), list):
        return _error(400, 'body must be a JSON object with a "widgets" list')
    entries = [_raw_entry(item) for item in body["widgets"]]
    if any(entry is None for entry in entries):
        return _error(400, 'each widget needs a "widget_id", a "mode" (grid, fullscreen or off) and a "settings" object')
    sent_connections = body.get("connections", {})
    if not isinstance(sent_connections, dict):
        return _error(400, '"connections" must be a JSON object')
    sent_sleep = body.get("sleep")
    if "sleep" in body and not isinstance(sent_sleep, dict):
        return _error(400, '"sleep" must be a JSON object')
    sent_fan = body.get("fan")
    if "fan" in body and not isinstance(sent_fan, dict):
        return _error(400, '"fan" must be a JSON object')

    with _save_lock:
        raw = read_raw(registry.config_path)  # keeps anything the page does not edit
        # Theme and appearance: what the page sent, else what is in use now. Writing both also
        # rewrites the old "theme: dark|light|auto" spelling in its new form.
        look_problems = []
        theme, appearance = body.get("theme", registry.config.theme), body.get("appearance", registry.config.appearance)
        if not isinstance(theme, str) or theme not in THEMES:
            look_problems.append(f"theme: must be one of {', '.join(THEMES)}")
        if not isinstance(appearance, str) or appearance not in APPEARANCES:
            look_problems.append(f"appearance: must be one of {', '.join(APPEARANCES)}")
        if look_problems:
            return jsonify({"error": "not saved", "problems": look_problems}), 400
        raw["theme"], raw["appearance"] = theme, appearance
        if isinstance(body.get("grid"), dict):
            raw["grid"] = {"columns": body["grid"].get("columns"), "rows": body["grid"].get("rows")}
        raw["widgets"] = entries
        # Sleep: what the page sent, checked below with the rest. Left out, the stored section is
        # kept, rewritten from what is in use so unquoted times (read as minutes) become "HH:MM".
        if sent_sleep is not None:
            raw["sleep"] = {"show": sent_sleep.get("show"), "times": sent_sleep.get("times")}
        elif "sleep" in raw:
            raw["sleep"] = sleep_times.to_view(registry.config.sleep)
        # Fan: switched off on the page, the section goes; otherwise its pin and temperatures, checked below.
        if sent_fan is not None:
            unit = sent_fan.get("unit", "C")
            if unit == "C":
                raw.pop("temperature_unit", None)
            else:
                raw["temperature_unit"] = unit   # anything but C or F is caught with the rest below
            if sent_fan.get("enabled") is True:
                raw["fan"] = {key: sent_fan.get(key) for key in ("pin", "on_at", "off_at")}
            else:
                raw.pop("fan", None)

        # Connections: the ones the page sent replace what is stored; the rest stay. Entries the
        # file holds that Foreground cannot use are dropped, as they are for widgets.
        stored = raw.get("connections") if isinstance(raw.get("connections"), dict) else {}
        kept = {name: value for name, value in stored.items() if name in connection_kinds.CONNECTIONS and isinstance(value, dict)}
        for name, sent in sent_connections.items():
            if name not in connection_kinds.CONNECTIONS:
                continue
            fields = _typed_connection(name, sent, kept.get(name, {}))
            if fields is None:
                return _error(400, f'connection "{name}" must be a JSON object of text fields')
            if any(fields.get(field.key) for field in connection_kinds.CONNECTIONS[name].fields):
                kept[name] = fields
            else:
                kept.pop(name, None)
        if kept:
            raw["connections"] = kept
        else:
            raw.pop("connections", None)

        problems = parse_config(raw, registry.manifests, env={}).problems
        if problems:
            return jsonify({"error": "not saved", "problems": list(problems)}), 400
        try:
            write_raw(registry.config_path, raw)
        except OSError as exc:
            return _error(500, f"could not write {registry.config_path.name}: {exc}")
        registry.reload_config()
        fg.sleep.set_config(registry.config.sleep)
        fg.fan.set_config(registry.config.fan)
        fg.boot_id = uuid.uuid4().hex   # pages that were offline during the save reload when they return
        fg.bus.publish("core", "reload", {})
    return jsonify(_settings_view())


@bp.post("/connections/<name>/test")
def test_connection(name: str):
    """Try a connection: the stored one, or what has been typed on the settings page but not saved yet."""
    if name not in connection_kinds.CONNECTIONS:
        return _error(404, f"unknown connection '{name}'")
    body = request.get_json(silent=True)
    stored = _fg().registry.config.connections.get(name, {})
    fields = _typed_connection(name, body if isinstance(body, dict) and body else stored, stored)
    if fields is None:
        return _error(400, "the body must be a JSON object of text fields")
    kind = connection_kinds.CONNECTIONS[name]
    missing = [field.label.lower() for field in kind.fields if field.required and not fields.get(field.key)]
    if missing:
        return jsonify({"ok": False, "error": f"Enter the {' and the '.join(missing)} first."})
    client = None
    try:
        client = connection_kinds.build(name, fields)
        answer = client.ping()
    except Exception as exc:  # unreachable, refused, not Home Assistant
        # A device's client may explain its own failures (a Roku's 403 is a setting on the TV, not a token).
        return jsonify({"ok": False, "error": getattr(client, "explain", connection_kinds.explain)(exc)})
    # A ping may name what answered (a receiver's model), for the settings page to show.
    return jsonify({"ok": True, "error": None, "detail": answer if isinstance(answer, str) else None})


@bp.get("/connections/<name>/entities")
def connection_entities(name: str):
    """What the stored connection has in one domain (?domain=calendar), for the settings page to offer."""
    if name not in connection_kinds.CONNECTIONS:
        return _error(404, f"unknown connection '{name}'")
    domain = request.args.get("domain", "")
    if not re.fullmatch(r"[a-z0-9_]+", domain):
        return _error(400, '"domain" must be the first part of an entity id, such as calendar')
    kind = connection_kinds.CONNECTIONS[name]
    client = connection_kinds.build(name, _fg().registry.config.connections.get(name))
    if client is None or not hasattr(client, "entities"):
        return jsonify({"ok": False, "entities": [], "error": f"Set up {kind.name} and save, then pick from a list here."})
    try:
        return jsonify({"ok": True, "entities": client.entities(domain), "error": None})
    except Exception as exc:  # unreachable, refused, not Home Assistant
        return jsonify({"ok": False, "entities": [], "error": f"{kind.name}: {connection_kinds.explain(exc)}"})
