"""Status widget backend: shows whether someone is busy, and takes the screen for meetings and focus time.

With the "address" setting it asks a status-pi (https://github.com/allaboutduncan/status-pi) for its
state every few seconds. Without it, it waits for one event, posted to /api/events/status by any
reporter. Both end up as the same facts. Every field is optional:
  status  {"mic_live": bool | null,
           "meeting": {"title", "ends_at"} | null,
           "next_meeting": {"title", "starts_at"} | null,
           "custom": {"text", "color", "expires_at"} | null,
           "timer": {"ends_at", "paused"} | null}
"mic_live" says whether the microphone is in use, and outranks the calendar: true is busy with or
without a meeting, false is not busy even with one under way (it ended early, or was never
joined). Leave it out, or send null, when the microphone cannot be read; only then does "meeting"
decide. The reporter should repeat it at least once a minute. Each claim carries a time limit, so the
screen is released on its own when the reporter goes quiet.
"""
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from flask import jsonify

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen

POLL_SECONDS = 10
TIMEOUT_SECONDS = 5
STATUS_PI_PORT = 8080

LABELS = {"busy": "BUSY", "meeting": "IN A MEETING", "free": "FREE", "unknown": "UNKNOWN"}

check_contact = None  # set by setup(); called on a timer, and directly by tests
poll = None           # likewise


def _obj(value):
    return value if isinstance(value, dict) else None


def evaluate(data: object, focus_keywords: list) -> dict:
    """Decide the state from the reported facts. The first rule that applies wins."""
    data = _obj(data) or {}
    custom = _obj(data.get("custom"))
    text = custom.get("text") if custom else None
    keywords = [k.lower() for k in (focus_keywords or []) if isinstance(k, str) and k.strip()]

    if data.get("mic_live") is True:
        return {"state": "busy", "claim": True, "label": LABELS["busy"]}
    if data.get("mic_live") is not False and _obj(data.get("meeting")):  # the calendar decides only when the mic is unknown
        return {"state": "meeting", "claim": True, "label": LABELS["meeting"]}
    if isinstance(text, str) and any(k in text.lower() for k in keywords):
        return {"state": "focus", "claim": True, "label": text}
    return {"state": "free", "claim": False, "label": LABELS["free"]}


def state_url(address: str) -> str | None:
    """Where a status-pi serves its state. None for an empty address; raises ValueError for a bad one."""
    address = (address or "").strip().rstrip("/")
    if not address:
        return None
    bare = "://" not in address
    parts = urllib.parse.urlsplit("http://" + address if bare else address)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"'{address}' is not an address")
    host = parts.netloc
    if bare and parts.port is None:
        host += f":{STATUS_PI_PORT}"
    return f"{parts.scheme}://{host}/api/state"


def _when(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def from_status_pi(payload: object, now: float) -> dict:
    """Turn a status-pi /api/state answer into the facts of a status event."""
    payload = _obj(payload) or {}
    mic_on = (_obj(payload.get("home_assistant")) or {}).get("mic_on")
    data = {"mic_live": mic_on if isinstance(mic_on, bool) else None}  # None: the status-pi cannot read the mic

    meeting, next_meeting, next_start = None, None, None
    pi_now = _when(payload.get("now"))
    events = payload.get("events") if isinstance(payload.get("events"), list) else []
    for event in events:
        if not isinstance(event, dict) or event.get("all_day"):
            continue
        start, end = _when(event.get("start")), _when(event.get("end"))
        try:
            if start <= pi_now < end:
                meeting = meeting or {"title": event.get("title"), "ends_at": event.get("end")}
            elif start > pi_now and (next_start is None or start < next_start):
                next_meeting, next_start = {"title": event.get("title"), "starts_at": event.get("start")}, start
        except TypeError:  # a missing time, or one with a time zone compared to one without
            continue
    data["meeting"], data["next_meeting"] = meeting, next_meeting

    status = _obj(payload.get("status")) or {}
    text = status.get("text")
    data["custom"] = None
    if isinstance(text, str) and text.strip():
        expires_in = status.get("expires_in")
        expires = isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0
        data["custom"] = {"text": text, "color": status.get("color"), "expires_at": _iso(now + expires_in) if expires else None}

    timer = _obj(payload.get("timer")) or {}
    seconds_left = timer.get("seconds_left")
    data["timer"] = None
    if isinstance(seconds_left, (int, float)) and not isinstance(seconds_left, bool) and seconds_left > 0:
        data["timer"] = {"ends_at": _iso(now + seconds_left), "paused": timer.get("paused") is True}
    return data


def setup(ctx):
    global check_contact, poll

    lock = threading.Lock()
    last = {"data": None, "received_at": None, "unknown_sent": False}

    def lost_contact_seconds() -> float:
        return float(ctx.settings().get("lost_contact_seconds") or 180)

    def view() -> dict:
        data, received_at = last["data"], last["received_at"]
        if received_at is None or clock() - received_at > lost_contact_seconds():
            return {
                "state": "unknown", "label": LABELS["unknown"], "meeting": None, "next_meeting": None,
                "custom": None, "timer": None, "received_at": received_at,
            }
        result = evaluate(data, ctx.settings().get("focus_keywords"))
        return {
            "state": result["state"],
            "label": result["label"],
            "meeting": _obj(data.get("meeting")),
            "next_meeting": _obj(data.get("next_meeting")),
            "custom": _obj(data.get("custom")),
            "timer": _obj(data.get("timer")),
            "received_at": received_at,
        }

    def on_status(data: dict) -> None:
        data = _obj(data) or {}
        with lock:
            last["data"], last["received_at"], last["unknown_sent"] = data, clock(), False
        if evaluate(data, ctx.settings().get("focus_keywords"))["claim"]:
            ctx.claim(ttl=lost_contact_seconds())
        else:
            ctx.release()
        ctx.emit("state", view())

    def _check_contact() -> None:
        """Tell frontends once when the reporter has gone quiet."""
        with lock:
            current = view()
            if current["state"] != "unknown" or last["received_at"] is None or last["unknown_sent"]:
                return
            last["unknown_sent"] = True
        ctx.emit("state", current)

    last_poll_error = [None]

    def _poll() -> None:
        """Ask the status-pi for its state. A failed poll changes nothing, so contact is lost in the usual way."""
        settings = ctx.settings()
        try:
            url = state_url(str(settings.get("address") or ""))
            if url is None:
                return
            token = str(settings.get("token") or "")
            request = urllib.request.Request(url, headers={"X-Auth-Token": token} if token else {})
            with opener(request, timeout=TIMEOUT_SECONDS) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # unreachable, wrong token, not a status-pi
            error = f"{type(exc).__name__}: {exc}"
            if error != last_poll_error[0]:  # say it once, not every few seconds
                ctx.log.warning("status-pi poll failed: %s", error)
                last_poll_error[0] = error
            return
        last_poll_error[0] = None
        on_status(from_status_pi(payload, clock()))

    check_contact = _check_contact
    poll = _poll
    ctx.on_event("status", on_status)
    ctx.every(30, _check_contact)
    ctx.every(POLL_SECONDS, _poll)

    @ctx.blueprint.get("/state")
    def state():
        return jsonify(view())
