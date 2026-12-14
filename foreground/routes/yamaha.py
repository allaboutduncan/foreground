"""The Yamaha receiver's panel on the control page: its state, and one thing done at a time.

Like the control page, these routes have no login. The receiver's address stays on the server.
"""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from .. import connections, yamaha

bp = Blueprint("yamaha", __name__, url_prefix="/api/devices/yamaha")


def _stored() -> dict:
    return current_app.extensions["foreground"].registry.config.connections.get("yamaha") or {}


def _receiver():
    return connections.build("yamaha", _stored())


def _answer(receiver):
    try:
        state = receiver.state()
    except Exception as exc:  # switched off at the wall, wrong address, not a Yamaha
        return jsonify({"set": True, "ok": False, "error": connections.explain(exc)})
    stored = _stored()
    state["inputs"] = yamaha.arrange(state["inputs"], state["input"], stored.get("names"), stored.get("shown"))
    return jsonify({"set": True, "ok": True, "error": None, **state})


@bp.get("")
def state():
    receiver = _receiver()
    if receiver is None:
        return jsonify({"set": False, "ok": False, "error": "Set up the receiver on the settings page."})
    return _answer(receiver)


@bp.get("/inputs")
def inputs():
    """The receiver's inputs under its own names, for the settings page to rename and choose from."""
    receiver = _receiver()
    if receiver is None:
        return jsonify({"set": False, "ok": False, "error": "Save the receiver's address first.", "inputs": []})
    try:
        return jsonify({"set": True, "ok": True, "error": None, "inputs": receiver.inputs()})
    except Exception as exc:
        return jsonify({"set": True, "ok": False, "error": connections.explain(exc), "inputs": []})


@bp.post("")
def act():
    """{"action": "power" | "input" | "volume" | "mute" | "program" | "bass" | "treble", "value": ...}, answered with the new state."""
    receiver = _receiver()
    if receiver is None:
        return jsonify({"error": "the receiver is not set up"}), 404
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("action"), str):
        return jsonify({"error": 'the body must be a JSON object with an "action"'}), 400
    try:
        receiver.act(body["action"], body.get("value"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception as exc:
        return jsonify({"set": True, "ok": False, "error": connections.explain(exc)}), 502
    return _answer(receiver)
