"""The calendar widget shows what is coming up on Home Assistant calendars."""
import json
import sys
from datetime import datetime

import pytest

URL = "/api/widgets/calendar/events?instance=calendar"
NOW = 1796070600.0   # 2026-11-30T14:30:00-06:00
WORK = "/api/calendars/calendar.work"
FAMILY = "/api/calendars/calendar.family"
CONNECTION = "connections:\n  home_assistant: {url: ha.local, token: abc}\n"


def timed(title, start, end):
    return {"summary": title, "start": {"dateTime": f"2026-11-30T{start}:00-06:00"}, "end": {"dateTime": f"2026-11-30T{end}:00-06:00"}}


WORK_EVENTS = [
    timed("Later", "17:00", "18:00"),
    timed("Design review", "14:00", "15:00"),
    timed("Over", "09:00", "10:00"),
    timed("Standup", "16:00", "16:15"),
]
FAMILY_EVENTS = [
    {"summary": "Holiday", "start": {"date": "2026-11-30"}, "end": {"date": "2026-12-02"}},
    timed("Dentist", "15:30", "16:00"),
]


def calendar_app(make_builtin_app, ha, settings, connection=True):
    text = (CONNECTION if connection else "") + f"widgets:\n  - {{id: calendar, col: 1, row: 1, settings: {json.dumps(settings)}}}\n"
    app = make_builtin_app(text)
    module = sys.modules["foreground_widget_calendar"]
    module.clock = lambda: NOW
    ha.answers[WORK] = WORK_EVENTS
    ha.answers[FAMILY] = FAMILY_EVENTS
    return app.test_client(), module


@pytest.fixture
def cal(make_builtin_app, ha):
    c, module = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work", "calendar.family"]})
    return c, module, ha


def titles(result):
    return [event["title"] for event in result["data"]["events"]]


def at(text):
    return datetime.fromisoformat(text)


# -- agenda ---------------------------------------------------------------------

EVENTS = [
    {"title": "Later", "start": "2026-11-30T17:00:00-06:00", "end": "2026-11-30T18:00:00-06:00", "all_day": False, "calendar": 1},
    {"title": "Holiday", "start": "2026-11-30T00:00:00-06:00", "end": "2026-12-01T00:00:00-06:00", "all_day": True, "calendar": 2},
    {"title": "Design review", "start": "2026-11-30T14:00:00-06:00", "end": "2026-11-30T15:00:00-06:00", "all_day": False, "calendar": 1},
    {"title": "Over", "start": "2026-11-30T09:00:00-06:00", "end": "2026-11-30T10:00:00-06:00", "all_day": False, "calendar": 1},
]


def test_agenda_sorts_events_and_drops_the_ones_that_are_over(cal):
    agenda = cal[1].agenda(EVENTS, at("2026-11-30T14:30:00-06:00"), show_all_day=True)
    assert [e["title"] for e in agenda["events"]] == ["Holiday", "Design review", "Later"]
    assert agenda["events"][1] == {
        "title": "Design review", "start": "2026-11-30T14:00:00-06:00", "end": "2026-11-30T15:00:00-06:00", "all_day": False, "calendar": 1,
    }
    assert agenda["now"] == "2026-11-30T14:30:00-06:00"


def test_agenda_can_leave_out_all_day_events(cal):
    agenda = cal[1].agenda(EVENTS, at("2026-11-30T14:30:00-06:00"), show_all_day=False)
    assert [e["title"] for e in agenda["events"]] == ["Design review", "Later"]


def test_agenda_skips_events_it_cannot_read(cal):
    events = [
        7, {"title": "No times"}, {"title": "Bad end", "start": "2026-11-30T15:00:00-06:00", "end": "soon"},
        {"title": "No zone", "start": "2026-11-30T15:00:00", "end": "2026-11-30T16:00:00"},
        {"title": 5, "start": "2026-11-30T15:00:00-06:00", "end": "2026-11-30T16:00:00-06:00"},
        {"title": "  ", "start": "2026-11-30T16:00:00-06:00", "end": "2026-11-30T17:00:00-06:00"},
    ]
    agenda = cal[1].agenda(events, at("2026-11-30T14:30:00-06:00"), show_all_day=True)
    assert [e["title"] for e in agenda["events"]] == ["Busy", "Busy"]
    assert cal[1].agenda("nonsense", at("2026-11-30T14:30:00-06:00"), True)["events"] == []


# -- the route --------------------------------------------------------------------


def test_events_from_every_calendar_are_merged_and_say_where_they_came_from(cal):
    c, module, ha = cal
    result = c.get(URL).get_json()
    assert titles(result) == ["Holiday", "Design review", "Dentist", "Standup", "Later"]
    assert [e["calendar"] for e in result["data"]["events"]] == [2, 1, 2, 1, 1]
    assert result["calendars"] == 2 and result["configured"] is True and result["missing"] is None
    assert result["stale"] is False and result["error"] is None and result["fetched_at"] == NOW
    assert ha.paths() == [WORK, FAMILY]
    assert all(r.get_header("Authorization") == "Bearer abc" for r in ha.requests)


def test_the_window_runs_from_now_for_the_days_asked(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work"], "days_ahead": 7})
    c.get(URL)
    asked = ha.requests[0].full_url
    start, end = (at(part.split("=")[1].replace("%3A", ":").replace("%2B", "+")) for part in asked.split("?")[1].split("&"))
    assert start.timestamp() == NOW and (end - start).days == 7


def test_the_default_window_is_two_days(cal):
    c, _, ha = cal
    c.get(URL)
    start, end = (at(part.split("=")[1].replace("%3A", ":").replace("%2B", "+")) for part in ha.requests[0].full_url.split("?")[1].split("&"))
    assert (end - start).days == 2


def test_answer_is_reused_for_refresh_seconds_but_events_still_end_on_time(cal):
    c, module, ha = cal
    c.get(URL)
    module.clock = lambda: NOW + 59
    c.get(URL)
    assert len(ha.requests) == 2   # one per calendar, once
    module.clock = lambda: NOW + 45 * 60 - 1500   # 14:50: nothing has ended
    assert "Design review" in titles(c.get(URL).get_json())
    module.clock = lambda: NOW + 31 * 60          # 15:01, and the answer is older than a minute
    result = c.get(URL).get_json()
    assert len(ha.requests) == 6 and "Design review" not in titles(result)


def test_an_event_that_ends_drops_out_between_two_reads(make_builtin_app, ha):
    c, module = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work"], "refresh_seconds": 3600})
    assert "Design review" in titles(c.get(URL).get_json())
    module.clock = lambda: NOW + 31 * 60
    assert "Design review" not in titles(c.get(URL).get_json()) and len(ha.requests) == 1


def test_one_calendar_failing_still_shows_the_others_and_keeps_its_last_events(cal):
    c, module, ha = cal
    c.get(URL)
    ha.answers[FAMILY] = OSError("unreachable")
    ha.answers[WORK] = WORK_EVENTS + [timed("New", "18:00", "19:00")]
    module.clock = lambda: NOW + 61
    result = c.get(URL).get_json()
    assert titles(result) == ["Holiday", "Design review", "Dentist", "Standup", "Later", "New"]
    assert result["stale"] is False and "calendar.family" in result["error"] and "unreachable" in result["error"]
    assert result["fetched_at"] == NOW + 61


def test_home_assistant_unreachable_serves_the_last_answer_marked_stale(cal):
    c, module, ha = cal
    c.get(URL)
    ha.answers[WORK] = ha.answers[FAMILY] = OSError("unreachable")
    module.clock = lambda: NOW + 600
    result = c.get(URL).get_json()
    assert titles(result)[0] == "Holiday" and result["stale"] is True and "unreachable" in result["error"]
    assert result["fetched_at"] == NOW   # when it last worked


def test_home_assistant_unreachable_with_no_history_gives_no_data(cal):
    c, module, ha = cal
    ha.answers[WORK] = ha.answers[FAMILY] = OSError("unreachable")
    result = c.get(URL).get_json()
    assert result["data"] is None and result["configured"] is True and "unreachable" in result["error"]
    c.get(URL)
    assert len(ha.requests) == 2   # not asked again on every request while it is down


def test_a_calendar_home_assistant_does_not_have_is_an_error_not_a_crash(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.nope"]})
    result = c.get(URL).get_json()
    assert result["data"] is None and "calendar.nope" in result["error"]


def test_an_answer_that_is_not_a_list_of_events_is_a_failure(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work"]})
    ha.answers[WORK] = {"message": "something else"}
    result = c.get(URL).get_json()
    assert result["data"] is None and result["error"]


def test_without_the_connection_nothing_is_fetched_and_the_widget_says_so(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work"]}, connection=False)
    result = c.get(URL).get_json()
    assert result == {"data": None, "configured": False, "missing": "connection", "stale": False, "fetched_at": None, "error": None, "calendars": 0}
    assert ha.requests == []


def test_without_calendars_nothing_is_fetched_and_the_widget_says_so(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": [" ", 5]})
    result = c.get(URL).get_json()
    assert (result["configured"], result["missing"], result["data"]) == (False, "calendars", None) and ha.requests == []


def test_a_calendar_named_twice_is_read_once(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work", " calendar.work "]})
    result = c.get(URL).get_json()
    assert ha.paths() == [WORK] and result["calendars"] == 1 and titles(result).count("Standup") == 1


def test_all_day_setting_is_applied(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.family"], "show_all_day": False})
    assert titles(c.get(URL).get_json()) == ["Dentist"]


def test_an_all_day_event_under_way_is_still_listed(cal):
    events = cal[0].get(URL).get_json()["data"]["events"]
    holiday = events[0]
    assert holiday["title"] == "Holiday" and holiday["all_day"] is True and at(holiday["start"]).tzinfo is not None


def test_changing_the_calendars_drops_the_cached_answer(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work"]})
    c.get(URL)
    r = c.put("/api/settings", json={"widgets": [{
        "widget_id": "calendar", "mode": "grid", "col": 1, "row": 1, "width": 1, "height": 1, "priority": None,
        "settings": {"calendars": ["calendar.family"]},
    }]})
    assert r.status_code == 200, r.get_json()
    assert titles(c.get(URL).get_json()) == ["Holiday", "Dentist"]


def test_changing_the_connection_drops_the_cached_answer(make_builtin_app, ha):
    c, _ = calendar_app(make_builtin_app, ha, {"calendars": ["calendar.work"]})
    c.get(URL)
    c.put("/api/settings", json={
        "connections": {"home_assistant": {"url": "other.local", "token": "new"}},
        "widgets": [{"widget_id": "calendar", "mode": "grid", "col": 1, "row": 1, "width": 1, "height": 1, "priority": None,
                     "settings": {"calendars": ["calendar.work"]}}],
    })
    c.get(URL)
    assert ha.requests[-1].full_url.startswith("http://other.local:8123/")


def test_unknown_instance_is_404(cal):
    assert cal[0].get("/api/widgets/calendar/events?instance=nope").status_code == 404
    assert cal[0].get("/api/widgets/calendar/events").status_code == 200
