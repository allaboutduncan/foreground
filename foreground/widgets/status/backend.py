"""Focus widget backend: shows whether someone is busy, and takes the screen for meetings and focus time.

(The widget's id is still "status": its hooks, its settings and its event keep that name.)

What it shows comes from three places.

Home Assistant, when the "busy_entity" or "meeting_calendars" setting is filled in and the Home
Assistant connection is set up: the entity is read every few seconds and the calendars once a minute.

Or one event, posted to /api/events/status by any reporter. Every field is optional:
  status  {"mic_live": bool | null,
           "meeting": {"title", "ends_at"} | null,
           "next_meeting": {"title", "starts_at"} | null,
           "custom": {"text", "color", "expires_at"} | null,
           "timer": {"ends_at", "paused"} | null}

Either way "mic_live" says whether the person is on a call (a microphone or camera in use), and
outranks the calendar: true is a meeting with or without one scheduled, false is free even with one
under way (it ended early, or was never joined). Only when it cannot be read does "meeting" decide.
One thing outranks the mic: a calendar event with a focus word in its title is busy, whatever the
mic says. A reporter should repeat its event at least once a minute. Each claim carries a time
limit, so the screen is released on its own when the reports stop.

And the person, by hand, from the widget's panel on the control page: a status of their own words
and a countdown timer. Those are kept in the widget's data folder, so they survive a restart, and
need neither Home Assistant nor a reporter.

The first of these that applies is what the widget shows:
  busy (focus time on the calendar), a meeting, the status set by hand, the timer, "done" for two
  minutes after it, free.
"""
import json
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone

from flask import jsonify, request

# Module level so tests can replace it.
clock = time.time

POLL_SECONDS = 3
CALENDAR_SECONDS = 60               # how often the meeting calendars are read again
CALENDAR_BACK = timedelta(hours=6)  # far enough back to catch a long meeting still under way
CALENDAR_AHEAD = timedelta(hours=36)
UNREADABLE = ("unknown", "unavailable", "")

TEXT_LENGTH = 24                    # of a status set by hand, and of a timer's label
COLORS = ("warn", "good", "bad", "accent")  # theme tokens: --fg-warn and so on
MAX_MINUTES = 7 * 24 * 60
MAX_TIMER_SECONDS = 24 * 60 * 60
DONE_SECONDS = 120                  # how long a finished timer reads "done"

LABELS = {"busy": "BUSY", "meeting": "IN A MEETING", "free": "FREE", "unknown": "UNKNOWN", "timer": "TIMER", "done": "DONE"}

check_contact = None  # set by setup(); called on a timer, and directly by tests
poll = None           # likewise
tick = None           # likewise


def _obj(value):
    return value if isinstance(value, dict) else None


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _keywords(focus_keywords: object) -> list:
    return [k.strip().lower() for k in (focus_keywords if isinstance(focus_keywords, list) else []) if isinstance(k, str) and k.strip()]


def _has_focus_word(text: object, keywords: list) -> bool:
    return isinstance(text, str) and any(k in text.lower() for k in keywords)


def evaluate(data: object, focus_keywords: list) -> dict:
    """Decide the state from the facts. The first rule that applies wins."""
    data = _obj(data) or {}
    custom = _obj(data.get("custom"))
    text = custom.get("text") if custom else None
    keywords = _keywords(focus_keywords)
    timer = _obj(data.get("timer"))
    meeting = _obj(data.get("meeting"))

    if meeting and _has_focus_word(meeting.get("title"), keywords):  # focus time on the calendar: the mic has no say
        return {"state": "busy", "claim": True, "label": LABELS["busy"]}
    if data.get("mic_live") is True:  # on a call, scheduled or not
        return {"state": "meeting", "claim": True, "label": LABELS["meeting"]}
    if data.get("mic_live") is not False and meeting:  # the calendar decides only when the mic is unknown
        return {"state": "meeting", "claim": True, "label": LABELS["meeting"]}
    if isinstance(text, str) and custom.get("manual") is True:  # set by hand: it says itself whether to take the screen
        return {"state": "focus", "claim": custom.get("take_screen") is True, "label": text}
    if _has_focus_word(text, keywords):
        return {"state": "focus", "claim": True, "label": text}
    if timer and timer.get("manual") is True:
        return {"state": "timer", "claim": False, "label": LABELS["timer"]}
    if data.get("done") is True:
        return {"state": "done", "claim": False, "label": LABELS["done"]}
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


def _iso(timestamp) -> str | None:
    return None if timestamp is None else datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def meetings(events: list, now: datetime, focus_keywords: object = None) -> tuple[dict | None, dict | None]:
    """(the meeting under way, the next one) from calendar events. Whole-day events are not meetings.

    Of several under way, one with a focus word in its title is the one named, so that focus time
    with a meeting booked over it still counts as focus time.
    """
    keywords = _keywords(focus_keywords)
    meeting, focus_found, next_meeting, next_start = None, False, None, None
    for event in events:
        if not isinstance(event, dict) or event.get("all_day"):
            continue
        start, end = _when(event.get("start")), _when(event.get("end"))
        try:
            if start <= now < end:
                focus = _has_focus_word(event.get("title"), keywords)
                if meeting is None or (focus and not focus_found):
                    meeting, focus_found = {"title": event.get("title"), "ends_at": event.get("end")}, focus
            elif start > now and (next_start is None or start < next_start):
                next_meeting, next_start = {"title": event.get("title"), "starts_at": event.get("start")}, start
        except TypeError:  # a missing time, or one with a time zone compared to one without
            continue
    return meeting, next_meeting


def clean_manual(raw: object) -> dict:
    """What was set by hand, from the saved file. Anything that is not sound is dropped."""
    raw = _obj(raw) or {}
    manual = {"status": None, "timer": None, "timer_done_at": None}

    status = _obj(raw.get("status"))
    if status and isinstance(status.get("text"), str) and status["text"].strip():
        expires_at = status.get("expires_at")
        manual["status"] = {
            "text": status["text"].strip()[:TEXT_LENGTH],
            "color": status.get("color") if status.get("color") in COLORS else COLORS[0],
            "expires_at": float(expires_at) if _number(expires_at) else None,
            "take_screen": status.get("take_screen") is True,
        }

    timer = _obj(raw.get("timer"))
    if timer:
        ends_at, remaining, duration = timer.get("ends_at"), timer.get("remaining"), timer.get("duration")
        running = _number(ends_at)
        paused = ends_at is None and _number(remaining) and remaining > 0
        if running or paused:
            label = timer.get("label")
            manual["timer"] = {
                "duration": float(duration) if _number(duration) else 0.0,
                "ends_at": float(ends_at) if running else None,
                "remaining": None if running else float(remaining),
                "label": label.strip()[:TEXT_LENGTH] if isinstance(label, str) else "",
            }

    if _number(raw.get("timer_done_at")):
        manual["timer_done_at"] = float(raw["timer_done_at"])
    return manual


def setup(ctx):
    global check_contact, poll, tick

    lock = threading.RLock()
    # "source" is "event" or "poll": who sent the facts in "data".
    last = {"data": None, "received_at": None, "unknown_sent": False, "source": None}
    calendar_cache = {"key": None, "fetched_at": None, "events": []}
    said = {"error": None, "view": None, "started": False}

    # -- what was set by hand, and where it is kept ----------------------------

    def manual_path():
        return ctx.data_dir / "manual.json"

    def load_manual() -> dict:
        try:
            return clean_manual(json.loads(manual_path().read_text(encoding="utf-8")))
        except FileNotFoundError:
            return clean_manual(None)
        except Exception as exc:  # unreadable, or not what was saved: start with nothing set
            ctx.log.warning("the saved status and timer cannot be read, starting without them: %s", exc)
            return clean_manual(None)

    manual = load_manual()

    def save_manual() -> None:
        try:
            path = manual_path()
            temporary = path.with_name(path.name + ".tmp")
            temporary.write_text(json.dumps(manual), encoding="utf-8")
            os.replace(temporary, path)
        except OSError as exc:  # it still works until the next restart
            ctx.log.warning("the status and timer could not be saved: %s", exc)

    def describe() -> dict:
        """What is set by hand, for the panel on the control page."""
        now = clock()
        status, timer = manual["status"], manual["timer"]
        return {
            "status": status and {
                "text": status["text"], "color": status["color"], "take_screen": status["take_screen"],
                "expires_at": _iso(status["expires_at"]),
            },
            "timer": timer and {
                "label": timer["label"], "duration": timer["duration"], "paused": timer["ends_at"] is None,
                "ends_at": _iso(timer["ends_at"]),
                "seconds_left": timer["remaining"] if timer["ends_at"] is None else max(0.0, timer["ends_at"] - now),
            },
            "done": manual["timer_done_at"] is not None,
            "colors": list(COLORS),
        }

    # -- the facts, and what they add up to -------------------------------------

    def lost_contact_seconds() -> float:
        return float(ctx.settings().get("lost_contact_seconds") or 180)

    def polled() -> tuple[str, list]:
        """The entity and the calendars to read from Home Assistant. Both empty: nothing to poll."""
        settings = ctx.settings()
        calendars = settings.get("meeting_calendars")
        calendars = [c.strip() for c in calendars if isinstance(c, str) and c.strip()] if isinstance(calendars, list) else []
        return str(settings.get("busy_entity") or "").strip(), calendars

    def facts() -> tuple[dict, bool]:
        """(the facts, whether a reporter that should be heard from is silent)."""
        data, received_at = last["data"], last["received_at"]
        silent = False
        if received_at is None:
            data, silent = {}, any(polled())  # nothing reports; silent only if something was set up to
        elif clock() - received_at > lost_contact_seconds():
            data, silent = {}, True
        data = dict(data or {})
        status, timer = manual["status"], manual["timer"]
        if status:
            data["custom"] = {
                "text": status["text"], "color": status["color"], "expires_at": _iso(status["expires_at"]),
                "take_screen": status["take_screen"], "manual": True,
            }
        if timer:
            paused = timer["ends_at"] is None
            data["timer"] = {"ends_at": _iso(timer["ends_at"]), "paused": paused, "label": timer["label"], "manual": True}
            if paused:
                data["timer"]["seconds_left"] = timer["remaining"]
        if manual["timer_done_at"] is not None:
            data["done"] = True
        return data, silent

    def view() -> dict:
        with lock:
            data, silent = facts()
            received_at = last["received_at"]
        result = evaluate(data, ctx.settings().get("focus_keywords"))
        if silent and result["state"] == "free":  # nobody can say whether the person is busy, and nothing was set by hand
            result = {"state": "unknown", "label": LABELS["unknown"]}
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
        """Send the state to the frontends: every time for a posted event, otherwise only on a change."""
        current = view()
        shown = {key: value for key, value in current.items() if key != "received_at"}
        if always or shown != said["view"]:
            said["view"] = shown
            ctx.emit("state", current)

    def apply(always: bool = False) -> None:
        """Take or give back the screen as the facts now stand, and tell the frontends.

        All under the lock. The timers, the poll and posted events run on different threads, and one
        that read the facts a moment earlier must not send its older state after a newer one.
        """
        with lock:
            data, _ = facts()
            result = evaluate(data, ctx.settings().get("focus_keywords"))
            if not result["claim"]:
                ctx.release()
            elif result["state"] == "focus" and (_obj(data.get("custom")) or {}).get("manual"):
                ctx.claim()  # set by hand: held until it is cleared or runs out, with or without a reporter
            else:
                ctx.claim(ttl=lost_contact_seconds())
            tell(always)

    def report(data: dict, source: str) -> None:
        with lock:
            last.update(data=data, received_at=clock(), unknown_sent=False, source=source)
            apply(always=source == "event")

    def on_status(data: dict) -> None:
        report(_obj(data) or {}, "event")

    def _check_contact() -> None:
        """When the reports have stopped: say so once, and let go of a screen taken on their word."""
        with lock:
            _, silent = facts()
            if not silent or last["received_at"] is None or last["unknown_sent"]:
                return
            last["unknown_sent"] = True
            apply(always=True)

    def _tick() -> None:
        """Every second: end a status that has run out, finish the timer, and stop saying "done"."""
        now = clock()
        changed = False
        with lock:
            status, timer = manual["status"], manual["timer"]
            if status and status["expires_at"] is not None and status["expires_at"] <= now:
                manual["status"], changed = None, True
            if timer and timer["ends_at"] is not None and timer["ends_at"] <= now:
                manual["timer"], manual["timer_done_at"], changed = None, now, True
            elif manual["timer_done_at"] is not None and now - manual["timer_done_at"] >= DONE_SECONDS:
                manual["timer_done_at"], changed = None, True
            if changed:
                save_manual()
            first, said["started"] = not said["started"], True
            if changed or first:  # first: a status saved before a restart takes the screen again
                apply()

    # -- Home Assistant ------------------------------------------------------------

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
                    apply()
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
        meeting, next_meeting = meetings(events, now, ctx.settings().get("focus_keywords"))
        report({"mic_live": mic, "meeting": meeting, "next_meeting": next_meeting, "custom": None, "timer": None}, "poll")

    check_contact = _check_contact
    poll = _poll
    tick = _tick
    ctx.on_event("status", on_status)
    ctx.every(30, _check_contact)
    ctx.every(POLL_SECONDS, _poll)
    ctx.every(1, _tick)

    # -- routes ------------------------------------------------------------------------

    @ctx.blueprint.get("/state")
    def state():
        return jsonify(view())

    def refuse(message: str):
        return jsonify({"error": message}), 400

    def changed():
        """After a change made by hand: keep it, act on it, and answer with what is now set."""
        save_manual()
        apply()
        return jsonify(describe())

    @ctx.blueprint.get("/manual")
    def get_manual():
        return jsonify(describe())

    @ctx.blueprint.post("/manual")
    def set_manual():
        """{"text", "color", "minutes", "take_screen"}: only "text" is needed. An empty text clears the status."""
        sent = request.get_json(silent=True)
        if not isinstance(sent, dict):
            return refuse("the body must be a JSON object")
        text, color, minutes = sent.get("text", ""), sent.get("color", COLORS[0]), sent.get("minutes")
        take_screen = sent.get("take_screen", True)
        if not isinstance(text, str):
            return refuse('"text" must be text')
        if color not in COLORS:
            return refuse(f'"color" must be one of {", ".join(COLORS)}')
        if minutes is not None and not (_number(minutes) and 0 < minutes <= MAX_MINUTES):
            return refuse(f'"minutes" must be a number up to {MAX_MINUTES}, or left out for no end')
        if not isinstance(take_screen, bool):
            return refuse('"take_screen" must be true or false')
        text = text.strip()[:TEXT_LENGTH]
        with lock:
            manual["status"] = {
                "text": text, "color": color, "take_screen": take_screen,
                "expires_at": None if minutes is None else clock() + minutes * 60,
            } if text else None
            return changed()

    @ctx.blueprint.delete("/manual")
    def clear_manual():
        with lock:
            manual["status"] = None
            return changed()

    @ctx.blueprint.post("/timer")
    def set_timer():
        """{"action": "start", "seconds", "label"}, or {"action": "pause" | "resume" | "stop"}."""
        sent = request.get_json(silent=True)
        if not isinstance(sent, dict):
            return refuse("the body must be a JSON object")
        action = sent.get("action")
        now = clock()
        with lock:
            timer = manual["timer"]
            if action == "start":
                seconds, label = sent.get("seconds"), sent.get("label", "")
                if not (_number(seconds) and 1 <= seconds <= MAX_TIMER_SECONDS):
                    return refuse(f'"seconds" must be a number from 1 to {MAX_TIMER_SECONDS}')
                if not isinstance(label, str):
                    return refuse('"label" must be text')
                manual["timer"] = {"duration": float(seconds), "ends_at": now + seconds, "remaining": None, "label": label.strip()[:TEXT_LENGTH]}
                manual["timer_done_at"] = None
            elif action == "pause":
                if timer and timer["ends_at"] is not None:
                    timer.update(remaining=max(1.0, timer["ends_at"] - now), ends_at=None)
            elif action == "resume":
                if timer and timer["ends_at"] is None:
                    timer.update(ends_at=now + timer["remaining"], remaining=None)
            elif action == "stop":
                manual["timer"], manual["timer_done_at"] = None, None
            else:
                return refuse('"action" must be start, pause, resume or stop')
            return changed()
