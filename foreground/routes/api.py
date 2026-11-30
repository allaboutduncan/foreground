"""JSON API: state, events from outside devices, the live stream, control and focus."""
from __future__ import annotations

import hmac
import json

from flask import Blueprint, Response, current_app, jsonify, request

bp = Blueprint("api", __name__, url_prefix="/api")

PING_SECONDS = 15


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
    return jsonify(
        {
            "theme": registry.config.theme,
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
                }
                for i in registry.instances.values()
            ],
            "focus": fg.arbiter.snapshot(),
            "problems": list(registry.config.problems),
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
    return jsonify({"instance_id": instance.instance_id, "widget_id": instance.widget_id, "settings": instance.settings})
