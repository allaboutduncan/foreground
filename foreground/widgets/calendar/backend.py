"""Calendar widget backend: the events a status-pi (https://github.com/allaboutduncan/status-pi) already has.

A status-pi reads one calendar, from Home Assistant or an ICS address, and lists its coming events
in GET /api/state. This widget asks for that list, so Foreground needs no Home Assistant token and
always shows the calendar chosen on the status-pi. How far ahead it sees is the status-pi's
"lookahead_hours".
"""
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

from flask import abort, jsonify, request

# Module level so tests can replace them.
clock = time.time
opener = urllib.request.urlopen

TIMEOUT_SECONDS = 5
STATUS_PI_PORT = 8080
MAX_EVENTS = 50
UNTITLED = "Busy"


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
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def agenda(payload: object, show_all_day: bool) -> dict:
    """Reduce a status-pi answer to the events still to come, soonest first. Raises ValueError when it is not one."""
    if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
        raise ValueError("the answer has no list of events; is this address a status-pi?")
    now = _when(payload.get("now"))
    if now is None:
        raise ValueError("the answer has no time; is this address a status-pi?")
    found = []
    for event in payload["events"]:
        if not isinstance(event, dict):
            continue
        start, end = _when(event.get("start")), _when(event.get("end"))
        all_day = event.get("all_day") is True
        if start is None or end is None or end <= now or (all_day and not show_all_day):
            continue
        title = event.get("title")
        found.append((start, not all_day, {
            "title": title.strip() if isinstance(title, str) and title.strip() else UNTITLED,
            "start": event["start"], "end": event["end"], "all_day": all_day,
        }))
    found.sort(key=lambda item: item[:2])
    return {"now": payload["now"], "events": [item[2] for item in found[:MAX_EVENTS]]}


def setup(ctx):
    cache = {}  # instance_id -> {"payload", "fetched_at", "source"}
    lock = threading.Lock()

    def fetch(url: str, token: str) -> dict:
        ask = urllib.request.Request(url, headers={"X-Auth-Token": token} if token else {})
        with opener(ask, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
        agenda(payload, True)  # refuse an answer that is not a status-pi before it is cached
        return payload

    def answer(data, configured=True, stale=False, fetched_at=None, error=None):
        return jsonify({"data": data, "configured": configured, "stale": stale, "fetched_at": fetched_at, "error": error})

    @ctx.blueprint.get("/events")
    def events():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        settings = ctx.settings(instance_id)
        show_all_day = settings.get("show_all_day") is not False
        token = str(settings.get("token") or "")
        try:
            url = state_url(str(settings.get("address") or ""))
        except ValueError as exc:
            return answer(None, error=str(exc))
        if url is None:
            return answer(None, configured=False)
        try:
            max_age = max(10, int(settings.get("refresh_seconds") or 60))
        except (TypeError, ValueError):
            max_age = 60
        with lock:
            entry = cache.get(instance_id)
            if entry and entry["source"] != (url, token):
                entry = None  # the address or token was changed on the settings page
            now = clock()
            if not entry or now - entry["fetched_at"] >= max_age:
                try:
                    entry = {"payload": fetch(url, token), "fetched_at": now, "source": (url, token)}
                    cache[instance_id] = entry
                except Exception as exc:  # unreachable, wrong token, not a status-pi
                    ctx.log.warning("calendar fetch failed for %s: %s", instance_id, exc)
                    error = f"{type(exc).__name__}: {exc}"
                    if not entry:
                        return answer(None, error=error)
                    return answer(agenda(entry["payload"], show_all_day), stale=True, fetched_at=entry["fetched_at"], error=error)
            return answer(agenda(entry["payload"], show_all_day), fetched_at=entry["fetched_at"])
