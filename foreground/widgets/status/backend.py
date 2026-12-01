"""Focus widget backend: shows whether someone is busy, and takes the screen for meetings and focus time.

(The widget's id is still "status": its hooks, its settings and its event keep that name.)

The facts come from one of two places.

Home Assistant, when the "busy_entity" or "meeting_calendars" setting is filled in and the Home
Assistant connection is set up: the entity is read every few seconds and the calendars once a minute.

Or one event, posted to /api/events/status by any reporter. Every field is optional:
  status  {"mic_live": bool | null,
           "meeting": {"title", "ends_at"} | null,
           "next_meeting": {"title", "starts_at"} | null,
           "custom": {"text", "color", "expires_at"} | null,
           "timer": {"ends_at", "paused"} | null}

Either way "mic_live" says whether the person is busy (a microphone or camera in use), and outranks
the calendar: true is busy with or without a meeting, false is not busy even with one under way (it
ended early, or was never joined). Only when it cannot be read does "meeting" decide. A reporter
should repeat its event at least once a minute. Each claim carries a time limit, so the screen is
released on its own when the reports stop.
"""
import threading
import time
from datetime import datetime, timedelta, timezone

from flask import jsonify

# Module level so tests can replace it.
clock = time.time

POLL_SECONDS = 3
CALENDAR_SECONDS = 60               # how often the meeting calendars are read again
CALENDAR_BACK = timedelta(hours=6)  # far enough back to catch a long meeting still under way
CALENDAR_AHEAD = timedelta(hours=36)
UNREADABLE = ("unknown", "unavailable", "")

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


def _state_name(value: object) -> str:
    # In a hand-written foreground.yaml an unquoted on or off is read as true or false.
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value).strip().lower()


def mic_on(state: object, match: str, states: object) -> bool | None:
    """Whether an entity's state means busy. None when the state says nothing (unknown, unavailable).

    any_of: busy when the state is one of the listed ones, as for a camera's binary_sensor ("on").
    none_of: busy when it is anything else, as for a sensor that names the microphone in use and
    reads "Inactive" otherwise.
    """
    if not isinstance(state, str) or state.strip().lower() in UNREADABLE:
        return None
    listed = {_state_name(item) for item in (states if isinstance(states, list) else [])}
    found = state.strip().lower() in listed
    return not found if match == "none_of" else found


def _when(value):
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def meetings(events: list, now: datetime) -> tuple[dict | None, dict | None]:
    """(the meeting under way, the next one) from calendar events. Whole-day events are not meetings."""
    meeting, next_meeting, next_start = None, None, None
    for event in events:
        if not isinstance(event, dict) or event.get("all_day"):
            continue
        start, end = _when(event.get("start")), _when(event.get("end"))
        try:
            if start <= now < end:
                meeting = meeting or {"title": event.get("title"), "ends_at": event.get("end")}
            elif start > now and (next_start is None or start < next_start):
                next_meeting, next_start = {"title": event.get("title"), "starts_at": event.get("start")}, start
        except TypeError:  # a missing time, or one with a time zone compared to one without
            continue
    return meeting, next_meeting


def setup(ctx):
    global check_contact, poll

    lock = threading.Lock()
    # "source" is "event" or "poll": who sent the facts in "data".
    last = {"data": None, "received_at": None, "unknown_sent": False, "source": None}
    calendar_cache = {"key": None, "fetched_at": None, "events": []}
    said = {"error": None, "view": None}

    def lost_contact_seconds() -> float:
        return float(ctx.settings().get("lost_contact_seconds") or 180)

    def polled() -> tuple[str, list]:
        """The entity and the calendars to read from Home Assistant. Both empty: nothing to poll."""
        settings = ctx.settings()
        calendars = settings.get("meeting_calendars")
        calendars = [c.strip() for c in calendars if isinstance(c, str) and c.strip()] if isinstance(calendars, list) else []
        return str(settings.get("busy_entity") or "").strip(), calendars

    def view() -> dict:
        data, received_at = last["data"], last["received_at"]
        if received_at is None and not any(polled()):
            data = {}  # nothing reports and nothing should: free, not out of contact
        elif received_at is None or clock() - received_at > lost_contact_seconds():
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

    def tell(always: bool) -> None:
        """Send the state to the frontends: every time for a posted event, only on a change for a poll."""
        current = view()
        shown = {key: value for key, value in current.items() if key != "received_at"}
        if always or shown != said["view"]:
            said["view"] = shown
            ctx.emit("state", current)

    def report(data: dict, source: str) -> None:
        with lock:
            last.update(data=data, received_at=clock(), unknown_sent=False, source=source)
        if evaluate(data, ctx.settings().get("focus_keywords"))["claim"]:
            ctx.claim(ttl=lost_contact_seconds())
        else:
            ctx.release()
        tell(always=source == "event")

    def on_status(data: dict) -> None:
        report(_obj(data) or {}, "event")

    def _check_contact() -> None:
        """Tell frontends once when the reports have stopped."""
        with lock:
            current = view()
            if current["state"] != "unknown" or last["received_at"] is None or last["unknown_sent"]:
                return
            last["unknown_sent"] = True
        said["view"] = {key: value for key, value in current.items() if key != "received_at"}
        ctx.emit("state", current)

    def complain(error: str | None) -> None:
        if error and error != said["error"]:  # say it once, not every few seconds
            ctx.log.warning("Home Assistant: %s", error)
        said["error"] = error

    def calendar_events(ha, calendars: list, now: datetime) -> list:
        """The calendars' events, read again once a minute. A failed read keeps what was read before."""
        key = (ha.url, tuple(calendars))
        if calendar_cache["key"] != key:
            calendar_cache.update(key=key, fetched_at=None, events=[])
        fetched_at = calendar_cache["fetched_at"]
        if fetched_at is None or clock() - fetched_at >= CALENDAR_SECONDS:
            calendar_cache["fetched_at"] = clock()  # also after a failure: try again in a minute, not in 3 seconds
            events = []
            for calendar in calendars:
                events.extend(ha.calendar_events(calendar, now - CALENDAR_BACK, now + CALENDAR_AHEAD))
            calendar_cache["events"] = events
        return calendar_cache["events"]

    def _poll() -> None:
        """Read the busy entity and the meeting calendars from Home Assistant.

        A failed poll changes nothing, so contact is lost in the usual way.
        """
        entity, calendars = polled()
        if not entity and not calendars:
            with lock:
                stale = last["source"] == "poll"
                if stale:  # the settings no longer name anything to read: forget what was read
                    last.update(data=None, received_at=None, unknown_sent=False, source=None)
            if stale:
                ctx.release()
                tell(always=False)
            return
        try:
            ha = ctx.connection("home_assistant")
            if ha is None:
                raise LookupError("not set up in Settings, so the busy entity and the calendars cannot be read")
            mic = None
            if entity:
                found = ha.state(entity)
                if found is None:
                    raise LookupError(f"there is no entity '{entity}'")
                settings = ctx.settings()
                mic = mic_on(found.get("state"), settings.get("busy_match"), settings.get("busy_states"))
        except Exception as exc:  # unreachable, wrong token, no such entity
            complain(f"{type(exc).__name__}: {exc}")
            return
        now = datetime.fromtimestamp(clock(), timezone.utc)
        try:
            events = calendar_events(ha, calendars, now) if calendars else []
            complain(None)
        except Exception as exc:  # the entity was read, so report it; the calendars keep their last answer
            complain(f"calendar: {type(exc).__name__}: {exc}")
            events = calendar_cache["events"]
        meeting, next_meeting = meetings(events, now)
        report({"mic_live": mic, "meeting": meeting, "next_meeting": next_meeting, "custom": None, "timer": None}, "poll")

    check_contact = _check_contact
    poll = _poll
    ctx.on_event("status", on_status)
    ctx.every(30, _check_contact)
    ctx.every(POLL_SECONDS, _poll)

    @ctx.blueprint.get("/state")
    def state():
        return jsonify(view())
