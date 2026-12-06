"""Cameras widget backend: Home Assistant camera pictures, and a takeover when the doorbell rings or motion starts.

Pictures come through Foreground (GET /snapshot), fetched from Home Assistant's camera proxy with the stored
token, so the token never reaches a page. Each picture is shared for a second, however many pages ask.

Rings and motion are read from Home Assistant every 2 seconds. Which entities are watched:
- the ones ticked in the "triggers" setting, or, when none are,
- the motion and doorbell entities on the same device as a chosen camera.
Devices and areas come from one template rendered by Home Assistant (POST /api/template), read every
10 minutes; when templates are refused, from /api/states, which knows no devices.

A binary sensor fires when it goes from off to on. An event entity (a doorbell's "ring", a camera's
"motion") fires when its state, the time of its last event, changes. The first answer only teaches
what is normal, so a restart never fires.
"""
import json
import threading
import time

from flask import Response, abort, jsonify, request

# Module level so tests can replace it.
clock = time.time

POLL_SECONDS = 2
DISCOVER_SECONDS = 600
RETRY_SECONDS = 60
SNAPSHOT_SECONDS = 1.0
TAKEOVERS = ("both", "ring", "motion", "none")
DEFAULT_TAKEOVER_SECONDS = 30
DEFAULT_REFRESH_SECONDS = 3

# Endings of an entity id that mean a press of the doorbell: Reolink's _visitor, Ring's _ding, UniFi's _doorbell.
RING_WORDS = {"doorbell", "ding", "visitor", "ring", "chime", "press", "pressed"}
MOTION_CLASSES = {"motion", "occupancy", "moving"}
MISSING = object()

# Every camera, binary sensor and event entity, with what tells a ring from motion and a camera from another.
TEMPLATE = """{%- set ns = namespace(rows=[]) -%}
{%- for s in (states.camera | list) + (states.binary_sensor | list) + (states.event | list) -%}
{%- set ns.rows = ns.rows + [{"id": s.entity_id, "name": s.name, "class": s.attributes.device_class | default("", true),
  "device": device_id(s.entity_id) or "", "area": area_id(s.entity_id) or ""}] -%}
{%- endfor -%}
{{ ns.rows | tojson }}"""

# These globals are replaced by setup(); tests call them.
poll = None


def kind(found: dict) -> str | None:
    """"ring", "motion" or None for an entity as discovered ({"id", "class"})."""
    entity_id = found.get("id") if isinstance(found, dict) else None
    if not isinstance(entity_id, str) or "." not in entity_id:
        return None
    domain, _, rest = entity_id.partition(".")
    device_class = found.get("class") if isinstance(found.get("class"), str) else ""
    last = rest.rsplit("_", 1)[-1]
    if domain == "event":
        if device_class == "doorbell":
            return "ring"
        if device_class == "motion":
            return "motion"
        return "ring" if last in RING_WORDS else None
    if domain == "binary_sensor":
        if last in RING_WORDS:
            return "ring"
        return "motion" if device_class in MOTION_CLASSES else None
    return None


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _rows(raw) -> list[dict]:
    """Discovered entities as {"id", "name", "class", "device", "area"}, all text."""
    rows = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not _text(item.get("id")):
            continue
        entity_id = _text(item["id"])
        rows.append({
            "id": entity_id, "name": _text(item.get("name")) or entity_id, "class": _text(item.get("class")),
            "device": _text(item.get("device")), "area": _text(item.get("area")),
        })
    return rows


def _whole(value, default: int, low: int, high: int) -> int:
    try:
        return min(high, max(low, int(value)))
    except (TypeError, ValueError):
        return default


def cameras_of(settings: dict) -> list[str]:
    chosen = settings.get("cameras")
    chosen = [_text(c) for c in chosen if _text(c).startswith("camera.")] if isinstance(chosen, list) else []
    return list(dict.fromkeys(chosen))


def takeover_of(settings: dict) -> str:
    return settings.get("takeover") if settings.get("takeover") in TAKEOVERS else "both"


def takeover_seconds(settings: dict) -> int:
    return _whole(settings.get("takeover_seconds"), DEFAULT_TAKEOVER_SECONDS, 5, 600)


def refresh_seconds(settings: dict) -> int:
    return _whole(settings.get("refresh_seconds"), DEFAULT_REFRESH_SECONDS, 1, 60)


def watched(settings: dict, rows: list[dict]) -> dict[str, tuple[str, str]]:
    """entity id -> (kind, camera) for one placement."""
    cams = cameras_of(settings)
    if not cams:
        return {}
    by_id = {row["id"]: row for row in rows}
    chosen = settings.get("triggers")
    chosen = [_text(t) for t in chosen if _text(t)] if isinstance(chosen, list) else []
    if not chosen:
        devices = {by_id[c]["device"] for c in cams if c in by_id and by_id[c]["device"]}
        chosen = [row["id"] for row in rows if row["device"] in devices and kind(row)]
    found = {}
    for entity_id in dict.fromkeys(chosen):
        row = by_id.get(entity_id, {"id": entity_id, "class": "", "device": "", "area": ""})
        camera = None
        for key in ("device", "area"):  # the camera on the same device, else in the same area, else the first
            if row.get(key):
                camera = next((c for c in cams if by_id.get(c, {}).get(key) == row[key]), None)
            if camera:
                break
        found[entity_id] = (kind(row) or "motion", camera or cams[0])  # a ticked entity nothing describes is motion
    return found


def setup(ctx):
    global poll
    lock = threading.Lock()
    discovery = {"source": None, "at": None, "tried": None, "rows": [], "error": None}
    seen = {}       # entity id -> its last state that meant something
    alerts = {}     # instance id -> {"kind", "camera", "at"}
    pictures = {}   # (address, token, camera) -> {"at", "body", "kind"}
    picture_locks = {}

    def discover(ha) -> list[dict]:
        """What Home Assistant has, read again every 10 minutes (every minute after a failure)."""
        source = (ha.url, ha.token)
        now = clock()
        with lock:
            if discovery["source"] == source:
                fresh = discovery["at"] is not None and now - discovery["at"] < DISCOVER_SECONDS
                retried = discovery["tried"] is not None and now - discovery["tried"] < RETRY_SECONDS
                if fresh or retried:
                    return discovery["rows"]
            else:
                discovery.update(source=source, at=None, rows=[], error=None)
            discovery["tried"] = now
        rows, error = None, None
        try:
            rows = _rows(json.loads(ha.render(TEMPLATE)))
        except Exception as exc:  # templates refused or not understood: fall back to states, which know no devices
            ctx.log.info("the discovery template failed (%s); reading states instead", exc)
            try:
                answer = ha.get("/api/states")
                rows = _rows([
                    {"id": item.get("entity_id"), "name": (item.get("attributes") or {}).get("friendly_name"),
                     "class": (item.get("attributes") or {}).get("device_class")}
                    for item in answer if isinstance(item, dict)
                    and str(item.get("entity_id", "")).split(".")[0] in ("camera", "binary_sensor", "event")
                ] if isinstance(answer, list) else [])
            except Exception as again:  # unreachable, wrong token
                ctx.log.warning("Home Assistant could not be asked what it has: %s", again)
                error = f"Home Assistant: {type(again).__name__}: {again}"
        with lock:
            if discovery["source"] != source:
                return rows or []
            if rows is not None:
                discovery.update(rows=rows, at=now, error=None)
            else:
                discovery["error"] = error
            return discovery["rows"]

    def changed(entity_id: str, value) -> bool:
        """Whether this state is a new ring or new motion. Remembers it either way."""
        if not isinstance(value, str) or value in ("", "unavailable"):
            return False
        with lock:
            before = seen.get(entity_id, MISSING)
            if entity_id.startswith("binary_sensor."):
                if value not in ("on", "off"):
                    return False
                seen[entity_id] = value
                return before == "off" and value == "on"
            seen[entity_id] = value
            return before is not MISSING and value != "unknown" and value != before

    def fire(instance_id: str, settings: dict, what: str, camera: str) -> None:
        takes = takeover_of(settings) in ("both", what)
        with lock:
            alerts[instance_id] = {"kind": what, "camera": camera, "at": clock()}
        ctx.emit("alert", {"instance": instance_id, "kind": what, "camera": camera, "takeover": takes})
        if takes:
            # A ring always shows, even when the last takeover was dismissed and more motion keeps it alive.
            ctx.claim(ttl=takeover_seconds(settings), instance_id=instance_id, renew=what == "ring")

    def _poll():
        ha = ctx.connection("home_assistant")
        if ha is None:
            return
        placements = {i: ctx.settings(i) for i in ctx.instances()}
        placements = {i: s for i, s in placements.items() if cameras_of(s)}
        if not placements:
            return
        rows = discover(ha)
        plans = {i: watched(s, rows) for i, s in placements.items()}
        for entity_id in sorted({e for plan in plans.values() for e in plan}):
            try:
                found = ha.state(entity_id)
            except Exception as exc:  # unreachable for a moment: the next poll asks again
                ctx.log.debug("%s could not be read: %s", entity_id, exc)
                continue
            if not changed(entity_id, found.get("state") if isinstance(found, dict) else None):
                continue
            for instance_id, plan in plans.items():
                if entity_id in plan:
                    fire(instance_id, placements[instance_id], *plan[entity_id])

    poll = _poll
    ctx.every(POLL_SECONDS, _poll)

    # -- routes ------------------------------------------------------------------------

    def placement():
        instance_id = request.args.get("instance") or (ctx.instances() or [""])[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        return instance_id, ctx.settings(instance_id)

    @ctx.blueprint.get("/state")
    def state():
        instance_id, settings = placement()
        cams = cameras_of(settings)
        ha = ctx.connection("home_assistant")
        answer = {
            "configured": False, "missing": None, "cameras": [], "takeover": takeover_of(settings),
            "refresh_seconds": refresh_seconds(settings), "takeover_seconds": takeover_seconds(settings),
            "alert": None, "error": None,
        }
        if ha is None:
            return jsonify(dict(answer, missing="connection"))
        if not cams:
            return jsonify(dict(answer, missing="cameras"))
        names = {row["id"]: row["name"] for row in discover(ha)}
        with lock:
            alert = alerts.get(instance_id)
            error = discovery["error"]
        if alert:
            age = round(max(0.0, clock() - alert["at"]), 1)
            alert = {"kind": alert["kind"], "camera": alert["camera"], "age": age} if age <= takeover_seconds(settings) else None
        return jsonify(dict(
            answer, configured=True, alert=alert, error=error,
            cameras=[{"id": c, "name": names.get(c, c)} for c in cams],
        ))

    @ctx.blueprint.get("/snapshot")
    def snapshot():
        _, settings = placement()
        camera = request.args.get("camera", "")
        if camera not in cameras_of(settings):
            abort(404)
        ha = ctx.connection("home_assistant")
        if ha is None:
            return Response("Home Assistant is not set up in Settings.", status=503, mimetype="text/plain")
        key = (ha.url, ha.token, camera)
        with lock:
            one = picture_locks.setdefault(key, threading.Lock())
        with one:  # pages asking at once share one request to Home Assistant
            entry = pictures.get(key)
            if entry is None or clock() - entry["at"] >= SNAPSHOT_SECONDS:
                try:
                    body, kind_of = ha.image(camera)
                except Exception as exc:  # unreachable, refused, camera off
                    ctx.log.warning("no picture from %s: %s", camera, exc)
                    return Response("Home Assistant did not give a picture.", status=502, mimetype="text/plain")
                entry = pictures[key] = {"at": clock(), "body": body, "kind": kind_of}
        return Response(entry["body"], mimetype=entry["kind"], headers={"Cache-Control": "no-store"})

    @ctx.blueprint.get("/triggers")
    def triggers():
        """Rings and motion Home Assistant has, for the "triggers" setting's list on the settings page."""
        ha = ctx.connection("home_assistant")
        if ha is None:
            return jsonify({"ok": False, "entities": [], "error": "Set up Home Assistant in Settings and save, then pick from a list here."})
        rows = discover(ha)
        with lock:
            error = discovery["error"]
        if error and not rows:
            return jsonify({"ok": False, "entities": [], "error": error})
        camera_on = {row["device"]: row["name"] for row in rows if row["id"].startswith("camera.") and row["device"]}
        offered = []
        for row in rows:
            what = kind(row)
            if what is None:
                continue
            camera = camera_on.get(row["device"]) if row["device"] else None
            detail = ("Doorbell" if what == "ring" else "Motion") + (f", {camera}" if camera else "")
            offered.append((what != "ring", camera is None, row["id"], {"id": row["id"], "name": row["name"], "detail": detail}))
        offered.sort(key=lambda item: item[:3])
        return jsonify({"ok": True, "entities": [item[3] for item in offered], "error": None})
