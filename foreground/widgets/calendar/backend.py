"""Calendar widget backend: what is coming up on one or more Home Assistant calendars.

The calendars are named in the "calendars" setting (calendar.work, calendar.family) and read through
the Home Assistant connection set up on the settings page. Their events are merged into one agenda;
each event carries the number of the calendar it came from, counted from 1 in the order of the setting.
"""
import threading
import time
from datetime import datetime, timedelta, timezone

from flask import abort, jsonify, request

# Module level so tests can replace it.
clock = time.time

MAX_EVENTS = 50
UNTITLED = "Busy"
DEFAULT_DAYS = 2
MAX_DAYS = 60


def _when(value):
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def agenda(events: object, now: datetime, show_all_day: bool) -> dict:
    """The events still to come, soonest first. Anything that cannot be read is left out."""
    found = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        start, end = _when(event.get("start")), _when(event.get("end"))
        all_day = event.get("all_day") is True
        if start is None or end is None or end <= now or (all_day and not show_all_day):
            continue
        title = event.get("title")
        found.append((start, not all_day, {
            "title": title.strip() if isinstance(title, str) and title.strip() else UNTITLED,
            "start": event["start"], "end": event["end"], "all_day": all_day, "calendar": event.get("calendar"),
        }))
    found.sort(key=lambda item: item[:2])
    return {"now": now.isoformat(), "events": [item[2] for item in found[:MAX_EVENTS]]}


def setup(ctx):
    cache = {}  # instance_id -> {"source", "fetched_at", "good_at", "events": {calendar: [event]}, "error", "failed"}
    lock = threading.Lock()

    def answer(data, missing=None, stale=False, fetched_at=None, error=None, calendars=0):
        return jsonify({
            "data": data, "configured": missing is None, "missing": missing, "stale": stale,
            "fetched_at": fetched_at, "error": error, "calendars": calendars,
        })

    def read(ha, calendars: list, now: datetime, days: int, entry: dict) -> None:
        """Ask for each calendar. One that fails keeps what it gave before; the others are still shown."""
        errors = []
        for number, calendar in enumerate(calendars, start=1):
            try:
                events = ha.calendar_events(calendar, now, now + timedelta(days=days))
            except Exception as exc:  # unreachable, wrong token, no such calendar
                ctx.log.warning("calendar %s could not be read: %s", calendar, exc)
                errors.append(f"{calendar}: {type(exc).__name__}: {exc}")
                continue
            entry["events"][calendar] = [dict(event, calendar=number) for event in events]
        entry["error"] = "; ".join(errors) or None
        entry["failed"] = len(errors)

    @ctx.blueprint.get("/events")
    def events():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        settings = ctx.settings(instance_id)
        show_all_day = settings.get("show_all_day") is not False
        calendars = settings.get("calendars")
        calendars = [c.strip() for c in calendars if isinstance(c, str) and c.strip()] if isinstance(calendars, list) else []
        calendars = list(dict.fromkeys(calendars))  # a calendar named twice is read once
        ha = ctx.connection("home_assistant")
        if ha is None:
            return answer(None, missing="connection")
        if not calendars:
            return answer(None, missing="calendars")
        try:
            max_age = max(10, int(settings.get("refresh_seconds") or 60))
        except (TypeError, ValueError):
            max_age = 60
        try:
            days = min(MAX_DAYS, max(1, int(settings.get("days_ahead") or DEFAULT_DAYS)))
        except (TypeError, ValueError):
            days = DEFAULT_DAYS
        source = (ha.url, ha.token, tuple(calendars), days)
        moment = clock()
        now = datetime.fromtimestamp(moment, timezone.utc).astimezone()
        with lock:
            entry = cache.get(instance_id)
            if entry and entry["source"] != source:
                entry = None  # the connection or the calendars were changed on the settings page
            if not entry or moment - entry["fetched_at"] >= max_age:
                before = entry or {"events": {}, "good_at": None}
                # "fetched_at" is when Home Assistant was last asked, "good_at" when it last answered.
                entry = {"source": source, "fetched_at": moment, "events": dict(before["events"]), "good_at": before["good_at"]}
                read(ha, calendars, now, days, entry)
                if entry["failed"] < len(calendars):
                    entry["good_at"] = moment
                cache[instance_id] = entry
            if not entry["events"]:
                return answer(None, error=entry["error"], calendars=len(calendars))
            merged = [event for calendar in calendars for event in entry["events"].get(calendar, [])]
            return answer(
                agenda(merged, now, show_all_day),
                stale=entry["failed"] == len(calendars),  # nothing could be read this time: this is the last answer
                fetched_at=entry["good_at"], error=entry["error"], calendars=len(calendars),
            )
