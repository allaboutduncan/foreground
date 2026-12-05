"""The Roku panel on the control page: every request to the TV goes through here, never from the page."""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request

from .. import connections, roku

bp = Blueprint("roku", __name__, url_prefix="/api/devices/roku")


def _client():
    return connections.build("roku", current_app.extensions["foreground"].registry.config.connections.get("roku"))


def _body() -> dict:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _not_set_up():
    return jsonify({"ok": False, "error": "No Roku TV is set up. Add one on the settings page."}), 404


def _send(action):
    try:
        action()
    except Exception as exc:  # unreachable, refused
        return jsonify({"ok": False, "error": roku.explain(exc)})
    return jsonify({"ok": True, "error": None})


@bp.get("/state")
def state():
    """{"ok", "name", "power" (on or off), "tv", "active" {"id", "name"}, "sources" [{"id", "name", "kind"}], "error"}."""
    client = _client()
    if client is None:
        return _not_set_up()
    try:
        return jsonify({"ok": True, "error": None, **client.state()})
    except Exception as exc:  # unreachable, not a Roku
        return jsonify({"ok": False, "error": roku.explain(exc)})


@bp.post("/key")
def key():
    client = _client()
    if client is None:
        return _not_set_up()
    name = _body().get("key")
    if not isinstance(name, str) or name not in roku.KEYS:
        return jsonify({"ok": False, "error": '"key" must be one of the keys the panel sends'}), 400
    return _send(lambda: client.key(name))


@bp.post("/power")
def power():
    client = _client()
    if client is None:
        return _not_set_up()
    on = _body().get("on")
    if not isinstance(on, bool):
        return jsonify({"ok": False, "error": '"on" must be true or false'}), 400
    return _send(lambda: client.key("PowerOn" if on else "PowerOff"))


@bp.post("/launch")
def launch():
    """Open one of the inputs or apps the TV listed, by id."""
    client = _client()
    if client is None:
        return _not_set_up()
    app_id = _body().get("id")
    if not isinstance(app_id, str) or not roku.APP_ID.fullmatch(app_id):
        return jsonify({"ok": False, "error": '"id" must be an input or app id'}), 400
    try:
        listed = any(source["id"] == app_id for source in client.sources())
    except Exception as exc:
        return jsonify({"ok": False, "error": roku.explain(exc)})
    if not listed:
        return jsonify({"ok": False, "error": "The TV does not list that input or app"}), 400
    return _send(lambda: client.launch(app_id))
