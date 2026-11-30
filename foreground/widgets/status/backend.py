"""Status widget backend: shows whether someone is busy, and takes the screen for meetings and focus time.

One event, posted to /api/events/status by a reporter such as status-pi. Every field is optional:
  status  {"mic_live": bool,
           "meeting": {"title", "ends_at"} | null,
           "next_meeting": {"title", "starts_at"} | null,
           "custom": {"text", "color", "expires_at"} | null,
           "timer": {"ends_at", "paused"} | null}
The reporter should repeat it at least once a minute. Each claim carries a time limit, so the
screen is released on its own when the reporter goes quiet.
"""
import threading
import time

from flask import jsonify

# Module level so tests can replace it.
clock = time.time

LABELS = {"busy": "BUSY", "meeting": "IN A MEETING", "free": "FREE", "unknown": "UNKNOWN"}

check_contact = None  # set by setup(); called on a timer, and directly by tests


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
    if _obj(data.get("meeting")):
        return {"state": "meeting", "claim": True, "label": LABELS["meeting"]}
    if isinstance(text, str) and any(k in text.lower() for k in keywords):
        return {"state": "focus", "claim": True, "label": text}
    return {"state": "free", "claim": False, "label": LABELS["free"]}


def setup(ctx):
    global check_contact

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

    check_contact = _check_contact
    ctx.on_event("status", on_status)
    ctx.every(30, _check_contact)

    @ctx.blueprint.get("/state")
    def state():
        return jsonify(view())
