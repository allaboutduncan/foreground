"""The Raspberry Pi panel on the control page: its temperature, and the fan's mode (auto, on or off)."""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from .. import pi

bp = Blueprint("pi", __name__, url_prefix="/api/devices/pi")


def _fan():
    return current_app.extensions["foreground"].fan


@bp.get("/state")
def state():
    """{"temperature" (°C or null), "controlled", "pin", "on_at", "off_at", "safety", "mode", "running", "error"}."""
    fan = _fan()
    fan.tick()
    return jsonify(fan.snapshot())


@bp.post("/mode")
def mode():
    """Set the fan to auto, on or off. On and off last until changed or until Foreground restarts."""
    body = request.get_json(silent=True)
    chosen = body.get("mode") if isinstance(body, dict) else None
    if not isinstance(chosen, str) or chosen not in pi.MODES:
        return jsonify({"error": f'"mode" must be one of {", ".join(pi.MODES)}'}), 400
    fan = _fan()
    if not fan.snapshot()["controlled"]:
        return jsonify({"error": "No fan is set up. Turn on fan control on the settings page."}), 404
    fan.set_mode(chosen)
    return jsonify(fan.snapshot())
