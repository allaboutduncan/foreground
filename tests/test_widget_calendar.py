"""The calendar widget shows the calendar a status-pi already reads from Home Assistant."""
import io
import json
import sys

import pytest

URL = "/api/widgets/calendar/events?instance=calendar"

PI_STATE = {
    "now": "2026-11-30T14:30:00-06:00",
    "home_assistant": {"mic_on": False},
    "events": [
        {"uid": "c", "title": "Later", "start": "2026-11-30T17:00:00-06:00", "end": "2026-11-30T18:00:00-06:00", "all_day": False},
        {"uid": "h", "title": "Holiday", "start": "2026-11-30T00:00:00-06:00", "end": "2026-12-01T00:00:00-06:00", "all_day": True},
        {"uid": "a", "title": "Design review", "start": "2026-11-30T14:00:00-06:00", "end": "2026-11-30T15:00:00-06:00", "all_day": False},
        {"uid": "x", "title": "Over", "start": "2026-11-30T09:00:00-06:00", "end": "2026-11-30T10:00:00-06:00", "all_day": False},
        {"uid": "b", "title": "Standup", "start": "2026-11-30T16:00:00-06:00", "end": "2026-11-30T16:15:00-06:00", "all_day": False},
    ],
}


class PiOpener:
    def __init__(self, payload=PI_STATE):
        self.requests = []
        self.payload = payload
        self.fail = False

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.fail:
            raise OSError("unreachable")
        body = self.payload if isinstance(self.payload, bytes) else json.dumps(self.payload).encode()
        return io.BytesIO(body)


def calendar_app(make_builtin_app, settings):
    app = make_builtin_app(f"widgets:\n  - {{id: calendar, col: 1, row: 1, settings: {json.dumps(settings)}}}\n")
    module = sys.modules["foreground_widget_calendar"]
    module.opener = PiOpener()
    module.clock = lambda: 1000.0
    return app.test_client(), module


@pytest.fixture
def cal(make_builtin_app):
    return calendar_app(make_builtin_app, {"address": "10.0.0.5", "token": "hunter2"})


def titles(result):
    return [event["title"] for event in result["data"]["events"]]


def test_agenda_sorts_events_and_drops_the_ones_that_are_over(cal):
    agenda = cal[1].agenda(PI_STATE, show_all_day=True)
    assert [e["title"] for e in agenda["events"]] == ["Holiday", "Design review", "Standup", "Later"]
    assert agenda["events"][1] == {
        "title": "Design review", "start": "2026-11-30T14:00:00-06:00", "end": "2026-11-30T15:00:00-06:00", "all_day": False,
    }
    assert agenda["now"] == "2026-11-30T14:30:00-06:00"


def test_agenda_can_leave_out_all_day_events(cal):
    agenda = cal[1].agenda(PI_STATE, show_all_day=False)
    assert [e["title"] for e in agenda["events"]] == ["Design review", "Standup", "Later"]


def test_agenda_skips_events_it_cannot_read(cal):
    payload = {"now": "2026-11-30T14:30:00-06:00", "events": [
        7, {"title": "No times"}, {"title": "Bad end", "start": "2026-11-30T15:00:00-06:00", "end": "soon"},
        {"title": "No zone", "start": "2026-11-30T15:00:00", "end": "2026-11-30T16:00:00"},
        {"title": 5, "start": "2026-11-30T15:00:00-06:00", "end": "2026-11-30T16:00:00-06:00"},
    ]}
    agenda = cal[1].agenda(payload, show_all_day=True)
    assert [e["title"] for e in agenda["events"]] == ["Busy"]


@pytest.mark.parametrize("payload", [None, [], "x", {}, {"events": "x"}, {"events": [], "now": 5}])
def test_agenda_refuses_an_answer_that_is_not_a_status_pi(cal, payload):
    with pytest.raises(ValueError):
        cal[1].agenda(payload, show_all_day=True)


def test_events_come_from_the_status_pi_with_its_token(cal):
    c, module = cal
    result = c.get(URL).get_json()
    request = module.opener.requests[0]
    assert request.full_url == "http://10.0.0.5:8080/api/state" and request.get_header("X-auth-token") == "hunter2"
    assert titles(result) == ["Holiday", "Design review", "Standup", "Later"]
    assert result["configured"] is True and result["stale"] is False and result["error"] is None


def test_no_token_sends_no_header(make_builtin_app):
    c, module = calendar_app(make_builtin_app, {"address": "10.0.0.5"})
    c.get(URL)
    assert module.opener.requests[0].get_header("X-auth-token") is None


def test_answer_is_reused_for_refresh_seconds(cal):
    c, module = cal
    c.get(URL)
    module.clock = lambda: 1000.0 + 59
    c.get(URL)
    assert len(module.opener.requests) == 1
    module.clock = lambda: 1000.0 + 61
    c.get(URL)
    assert len(module.opener.requests) == 2


def test_unreachable_status_pi_serves_the_last_answer_marked_stale(cal):
    c, module = cal
    c.get(URL)
    module.opener.fail = True
    module.clock = lambda: 5000.0
    result = c.get(URL).get_json()
    assert titles(result)[0] == "Holiday" and result["stale"] is True and "unreachable" in result["error"]


def test_unreachable_status_pi_with_no_history_gives_no_data(cal):
    c, module = cal
    module.opener.fail = True
    result = c.get(URL).get_json()
    assert result["data"] is None and result["configured"] is True and "unreachable" in result["error"]


@pytest.mark.parametrize("payload", [b"<html>not json</html>", {"focus": {}}, []])
def test_an_answer_from_something_else_is_a_failure(cal, payload):
    c, module = cal
    module.opener.payload = payload
    result = c.get(URL).get_json()
    assert result["data"] is None and result["error"]


def test_without_an_address_nothing_is_fetched_and_the_widget_says_so(make_builtin_app):
    c, module = calendar_app(make_builtin_app, {})
    result = c.get(URL).get_json()
    assert result == {"data": None, "configured": False, "stale": False, "fetched_at": None, "error": None}
    assert module.opener.requests == []


def test_a_bad_address_is_reported_not_fetched(make_builtin_app):
    c, module = calendar_app(make_builtin_app, {"address": "ftp://10.0.0.5"})
    result = c.get(URL).get_json()
    assert result["data"] is None and "not an address" in result["error"] and module.opener.requests == []


def test_all_day_setting_is_applied_without_asking_again(make_builtin_app):
    c, module = calendar_app(make_builtin_app, {"address": "10.0.0.5", "show_all_day": False})
    assert titles(c.get(URL).get_json()) == ["Design review", "Standup", "Later"]


def test_changing_the_address_drops_the_cached_answer(make_builtin_app):
    c, module = calendar_app(make_builtin_app, {"address": "10.0.0.5"})
    c.get(URL)
    r = c.put("/api/settings", json={"widgets": [{
        "widget_id": "calendar", "mode": "grid", "col": 1, "row": 1, "width": 1, "height": 1, "priority": None,
        "settings": {"address": "10.0.0.9"},
    }]})
    assert r.status_code == 200, r.get_json()
    c.get(URL)
    assert module.opener.requests[-1].full_url == "http://10.0.0.9:8080/api/state"


def test_unknown_instance_is_404(cal):
    assert cal[0].get("/api/widgets/calendar/events?instance=nope").status_code == 404
    assert cal[0].get("/api/widgets/calendar/events").status_code == 200
