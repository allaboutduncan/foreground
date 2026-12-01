"""JSON API: state, events from outside devices, the live stream, control and focus."""
from __future__ import annotations

import hmac
import json
import threading
import uuid

from flask import Blueprint, Response, current_app, jsonify, request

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
        "problems": list(config.problems),
    }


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

        problems = parse_config(raw, registry.manifests, env={}).problems
        if problems:
            return jsonify({"error": "not saved", "problems": list(problems)}), 400
        try:
            write_raw(registry.config_path, raw)
        except OSError as exc:
            return _error(500, f"could not write {registry.config_path.name}: {exc}")
        registry.reload_config()
        fg.boot_id = uuid.uuid4().hex   # pages that were offline during the save reload when they return
        fg.bus.publish("core", "reload", {})
    return jsonify(_settings_view())
