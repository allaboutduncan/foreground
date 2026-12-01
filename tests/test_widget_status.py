import sys

import pytest

AUTH = {"Authorization": "Bearer secret"}
MEETING = {"title": "Design review", "ends_at": "2026-11-30T15:00:00-06:00"}


@pytest.fixture
def status_mod(builtin_app):
    return sys.modules["foreground_widget_status"]


@pytest.mark.parametrize(
    "data,keywords,state,claim",
    [
        ({"mic_live": True}, ["focus"], "busy", True),
        ({"meeting": MEETING}, ["focus"], "meeting", True),
        ({"mic_live": None, "meeting": MEETING}, ["focus"], "meeting", True),
        ({"mic_live": True, "meeting": MEETING}, ["focus"], "busy", True),
        # A mic known to be off outranks the calendar: the meeting ended early, or was never joined.
        ({"mic_live": False, "meeting": MEETING}, ["focus"], "free", False),
        ({"mic_live": False, "meeting": MEETING, "custom": {"text": "focus"}}, ["focus"], "focus", True),
        ({"custom": {"text": "Deep FOCUS until 3"}}, ["focus"], "focus", True),
        ({"custom": {"text": "Back at 2"}}, ["focus"], "free", False),
        ({"timer": {"ends_at": "x", "paused": False}}, ["focus"], "free", False),
        ({"mic_live": True, "custom": {"text": "focus"}}, ["focus"], "busy", True),
        ({"custom": {"text": "Heads down"}}, ["focus", "heads down"], "focus", True),
        ({}, ["focus"], "free", False),
        ([1, 2], ["focus"], "free", False),
        ({"custom": "focus"}, ["focus"], "free", False),
        ({"mic_live": "yes"}, ["focus"], "free", False),
        ({"custom": {"text": "focus"}}, [], "free", False),
        ({"custom": {"text": "focus"}}, ["", 5], "free", False),
    ],
)
def test_evaluate(status_mod, data, keywords, state, claim):
    r = status_mod.evaluate(data, keywords)
    assert (r["state"], r["claim"]) == (state, claim)


def test_evaluate_labels(status_mod):
    assert status_mod.evaluate({"mic_live": True}, ["focus"])["label"] == "BUSY"
    assert status_mod.evaluate({"meeting": MEETING}, ["focus"])["label"] == "IN A MEETING"
    assert status_mod.evaluate({"custom": {"text": "Focus until 3"}}, ["focus"])["label"] == "Focus until 3"
    assert status_mod.evaluate({}, ["focus"])["label"] == "FREE"


def post(c, data):
    return c.post("/api/events/status", json={"event": "status", "data": data}, headers=AUTH)


def holder(c):
    return c.get("/api/state").get_json()["focus"]["holder"]


def state(c):
    return c.get("/api/widgets/status/state").get_json()


def test_meeting_takes_the_screen_over_a_playing_record_and_gives_it_back(builtin_client):
    builtin_client.post("/api/events/now-playing", json={"event": "audio", "data": {"matched": True}}, headers=AUTH)
    post(builtin_client, {"meeting": MEETING})
    assert holder(builtin_client) == "status"
    post(builtin_client, {})
    assert holder(builtin_client) == "now-playing"


def test_focus_status_claims_the_screen(builtin_client):
    post(builtin_client, {"custom": {"text": "Focus until 3", "color": "#e0a030"}})
    assert holder(builtin_client) == "status"
    assert state(builtin_client)["state"] == "focus" and state(builtin_client)["label"] == "Focus until 3"


def test_other_custom_status_shows_on_card_but_does_not_claim(builtin_client):
    post(builtin_client, {"custom": {"text": "Back at 2"}})
    assert holder(builtin_client) is None
    s = state(builtin_client)
    assert s["custom"]["text"] == "Back at 2" and s["state"] == "free"


def test_state_carries_meeting_and_next_meeting(builtin_client):
    nxt = {"title": "Standup", "starts_at": "2026-12-01T09:00:00-06:00"}
    post(builtin_client, {"meeting": MEETING, "next_meeting": nxt})
    s = state(builtin_client)
    assert set(s) == {"state", "label", "meeting", "next_meeting", "custom", "timer", "received_at"}
    assert s["meeting"] == MEETING and s["next_meeting"] == nxt and s["timer"] is None


def test_free_before_the_first_event_and_unknown_after_lost_contact(builtin_client, status_mod):
    # Nothing reports and nothing is set up to: free. Once a reporter has spoken, its silence shows.
    assert state(builtin_client)["state"] == "free" and state(builtin_client)["received_at"] is None
    status_mod.clock = lambda: 1000.0
    post(builtin_client, {"mic_live": True})
    assert state(builtin_client)["state"] == "busy"
    status_mod.clock = lambda: 1179.0
    assert state(builtin_client)["state"] == "busy"
    status_mod.clock = lambda: 1181.0
    assert state(builtin_client)["state"] == "unknown" and state(builtin_client)["label"] == "UNKNOWN"


def test_status_claim_carries_the_lost_contact_time_limit(builtin_app, builtin_client):
    now = [0.0]
    arbiter = builtin_app.extensions["foreground"].arbiter
    arbiter._clock = lambda: now[0]
    post(builtin_client, {"mic_live": True})
    now[0] = 179.0
    assert holder(builtin_client) == "status"
    now[0] = 181.0
    assert holder(builtin_client) is None  # no heartbeat for 3 minutes


def test_lost_contact_check_emits_unknown_once(builtin_app, builtin_client, status_mod):
    scheduler = builtin_app.extensions["foreground"].scheduler
    status_mod.clock = lambda: 1000.0
    post(builtin_client, {"mic_live": True})
    sub = builtin_app.extensions["foreground"].bus.subscribe()
    status_mod.clock = lambda: 2000.0
    status_mod.check_contact()
    status_mod.check_contact()
    first, second = sub.get(0.1), sub.get(0.05)
    assert first.event == "state" and first.data["state"] == "unknown" and second is None


def test_malformed_data_is_accepted_and_treated_as_free(builtin_client):
    r = builtin_client.post("/api/events/status", json={"event": "status", "data": {"meeting": "yes", "custom": 5}}, headers=AUTH)
    assert r.status_code == 202 and holder(builtin_client) is None
    s = state(builtin_client)
    assert s["state"] == "free" and s["meeting"] is None and s["custom"] is None


def test_state_event_is_emitted_to_frontends(builtin_app, builtin_client):
    sub = builtin_app.extensions["foreground"].bus.subscribe()
    post(builtin_client, {"mic_live": True})
    msgs = [sub.get(0.1), sub.get(0.1), sub.get(0.1)]
    assert any(m and m.event == "state" and m.data["state"] == "busy" for m in msgs)


# -- from Home Assistant -------------------------------------------------------

NOW = 1796070600.0   # 2026-11-30T14:30:00-06:00
MIC = "/api/states/binary_sensor.mic"
WORK = "/api/calendars/calendar.work"
HOME = "/api/calendars/calendar.home"
EVENTS = [
    {"summary": "Holiday", "start": {"date": "2026-11-30"}, "end": {"date": "2026-12-01"}},
    {"summary": "Design review", "start": {"dateTime": "2026-11-30T14:00:00-06:00"}, "end": {"dateTime": "2026-11-30T15:00:00-06:00"}},
    {"summary": "Later", "start": {"dateTime": "2026-11-30T17:00:00-06:00"}, "end": {"dateTime": "2026-11-30T18:00:00-06:00"}},
    {"summary": "Standup", "start": {"dateTime": "2026-11-30T16:00:00-06:00"}, "end": {"dateTime": "2026-11-30T16:15:00-06:00"}},
]


def ha_config(settings="{busy_entity: binary_sensor.mic, meeting_calendars: [calendar.work]}", connection=True):
    text = "connections:\n  home_assistant: {url: ha.local, token: abc}\n" if connection else ""
    return text + f"widgets:\n  - {{id: status, col: 1, row: 1, settings: {settings}}}\n"


@pytest.fixture
def ha_status(make_builtin_app, ha):
    """(client, module, Home Assistant) with the mic off and "Design review" under way."""
    def make(config=None):
        app = make_builtin_app(config or ha_config())
        module = sys.modules["foreground_widget_status"]
        module.clock = lambda: NOW
        ha.answers[MIC] = {"entity_id": "binary_sensor.mic", "state": "off"}
        ha.answers[WORK] = EVENTS
        return app.test_client(), module, ha

    return make


@pytest.mark.parametrize(
    "state,match,states,expected",
    [
        ("on", "any_of", ["on"], True),
        ("off", "any_of", ["on"], False),
        ("ON", "any_of", [" On "], True),
        ("Phillip's AirPods", "none_of", ["Inactive"], True),
        ("inactive", "none_of", ["Inactive"], False),
        ("on", "none_of", ["on"], False),
        ("unavailable", "any_of", ["on"], None),
        ("unknown", "none_of", ["Inactive"], None),
        ("", "any_of", ["on"], None),
        (None, "any_of", ["on"], None),
        ("on", "any_of", [True], True),      # an unquoted on in a hand-written foreground.yaml
        ("off", "any_of", [False], True),
        ("on", "any_of", "on", False),
        ("on", None, ["on"], True),
    ],
)
def test_mic_on(status_mod, state, match, states, expected):
    assert status_mod.mic_on(state, match, states) is expected


def test_poll_reads_the_entity_with_the_connection_and_takes_the_screen_when_busy(ha_status):
    c, module, ha = ha_status()
    ha.answers[MIC]["state"] = "on"
    module.poll()
    assert ha.requests[0].full_url == "http://ha.local:8123/api/states/binary_sensor.mic"
    assert ha.requests[0].get_header("Authorization") == "Bearer abc"
    assert state(c)["state"] == "busy" and holder(c) == "status"
    ha.answers[MIC]["state"] = "off"
    module.poll()
    assert state(c)["state"] == "free" and holder(c) is None


def test_the_busy_rule_comes_from_the_settings(ha_status):
    c, module, ha = ha_status(ha_config("{busy_entity: binary_sensor.mic, busy_match: none_of, busy_states: [Inactive]}"))
    ha.answers[MIC]["state"] = "Phillip's AirPods"
    module.poll()
    assert state(c)["state"] == "busy"
    ha.answers[MIC]["state"] = "Inactive"
    module.poll()
    assert state(c)["state"] == "free"


def test_poll_names_the_meeting_under_way_and_the_next_one(ha_status):
    c, module, ha = ha_status()
    module.poll()
    s = state(c)
    assert s["meeting"] == {"title": "Design review", "ends_at": "2026-11-30T15:00:00-06:00"}
    assert s["next_meeting"] == {"title": "Standup", "starts_at": "2026-11-30T16:00:00-06:00"}
    assert s["custom"] is None and s["timer"] is None
    asked = [r.full_url for r in ha.requests if "/api/calendars/" in r.full_url][0]
    assert "start=2026-11-30T14%3A30%3A00%2B00%3A00" in asked and "end=2026-12-02T08%3A30%3A00%2B00%3A00" in asked


# With an entity it can read, the calendar is ignored when deciding busy or free.
@pytest.mark.parametrize(
    "entity_state,holds,expected",
    [
        ("on", "status", "busy"),
        ("off", None, "free"),                # the meeting ended early, or has not been joined
        ("unavailable", "status", "meeting"),  # cannot tell: fall back to the calendar
    ],
)
def test_a_known_mic_outranks_the_calendar(ha_status, entity_state, holds, expected):
    c, module, ha = ha_status()
    ha.answers[MIC]["state"] = entity_state
    module.poll()
    assert state(c)["state"] == expected and state(c)["meeting"]["title"] == "Design review"
    assert holder(c) == holds


def test_calendars_alone_are_enough(ha_status):
    c, module, ha = ha_status(ha_config("{meeting_calendars: [calendar.work, calendar.home]}"))
    ha.answers[HOME] = [{"summary": "Dentist", "start": {"dateTime": "2026-11-30T15:30:00-06:00"}, "end": {"dateTime": "2026-11-30T16:00:00-06:00"}}]
    module.poll()
    assert MIC not in ha.paths()
    s = state(c)
    assert s["state"] == "meeting" and holder(c) == "status" and s["next_meeting"]["title"] == "Dentist"


def test_calendars_are_read_once_a_minute_but_a_meeting_still_ends_on_time(ha_status):
    c, module, ha = ha_status()
    ha.answers[MIC]["state"] = "unavailable"
    module.poll()
    module.clock = lambda: NOW + 30
    module.poll()
    assert ha.paths().count(WORK) == 1 and state(c)["state"] == "meeting"
    module.clock = lambda: NOW + 59
    ha.answers[WORK] = EVENTS[:1] + [dict(EVENTS[1], end={"dateTime": "2026-11-30T14:31:00-06:00"})]  # cut short
    module.poll()
    assert ha.paths().count(WORK) == 1 and state(c)["state"] == "meeting"
    module.clock = lambda: NOW + 61
    module.poll()
    assert ha.paths().count(WORK) == 2 and state(c)["state"] == "free" and holder(c) is None


def test_a_meeting_ends_between_two_reads_of_the_calendar(ha_status):
    c, module, ha = ha_status()
    ha.answers[MIC]["state"] = "unavailable"
    ha.answers[WORK] = [dict(EVENTS[1], end={"dateTime": "2026-11-30T14:30:20-06:00"})]
    module.poll()
    assert state(c)["state"] == "meeting"
    module.clock = lambda: NOW + 21
    module.poll()
    assert ha.paths().count(WORK) == 1 and state(c)["state"] == "free"


def test_a_failed_poll_changes_nothing_and_contact_is_lost_in_the_usual_way(ha_status):
    c, module, ha = ha_status()
    ha.answers[MIC]["state"] = "on"
    module.poll()
    ha.answers[MIC] = OSError("unreachable")
    module.clock = lambda: NOW + 100
    module.poll()
    assert state(c)["state"] == "busy"
    module.clock = lambda: NOW + 181
    module.poll()
    assert state(c)["state"] == "unknown"


def test_an_entity_home_assistant_does_not_have_reads_as_unknown(ha_status):
    c, module, ha = ha_status()
    del ha.answers[MIC]
    module.poll()
    assert state(c)["state"] == "unknown" and holder(c) is None


def test_an_entity_without_the_connection_reads_as_unknown_and_asks_nothing(ha_status):
    c, module, ha = ha_status(ha_config(connection=False))
    module.poll()
    assert ha.requests == [] and state(c)["state"] == "unknown"


def test_a_calendar_that_fails_does_not_hide_the_entity(ha_status):
    c, module, ha = ha_status()
    module.poll()
    ha.answers[WORK] = OSError("calendar down")
    ha.answers[MIC]["state"] = "on"
    module.clock = lambda: NOW + 61
    module.poll()
    s = state(c)
    assert s["state"] == "busy" and s["meeting"]["title"] == "Design review"   # the last answer is kept
    module.clock = lambda: NOW + 70
    module.poll()
    assert ha.paths().count(WORK) == 2   # tried again after a minute, not on every poll


def test_nothing_to_read_means_no_poll_and_free(ha_status):
    c, module, ha = ha_status(ha_config("{}"))
    module.poll()
    assert ha.requests == [] and state(c)["state"] == "free"


def test_a_poll_tells_the_frontends_only_when_something_changed(ha_status):
    c, module, ha = ha_status()
    sub = c.application.extensions["foreground"].bus.subscribe()

    def told():
        messages = [sub.get(0.05) for _ in range(4)]
        return [m.data["state"] for m in messages if m and m.topic == "status"]

    module.poll()
    module.poll()
    module.poll()
    assert told() == ["free"]
    ha.answers[MIC]["state"] = "on"
    module.poll()
    assert told() == ["busy"]


def test_taking_the_entity_out_of_the_settings_forgets_what_was_read(ha_status):
    c, module, ha = ha_status()
    ha.answers[MIC]["state"] = "on"
    module.poll()
    assert holder(c) == "status"
    registry = c.application.extensions["foreground"].registry
    registry.config_path.write_text(ha_config("{}"))
    registry.reload_config()
    module.clock = lambda: NOW + 1000
    module.poll()
    assert state(c)["state"] == "free" and holder(c) is None


def test_a_posted_event_still_works_beside_home_assistant(ha_status):
    c, module, ha = ha_status(ha_config("{}"))
    post(c, {"mic_live": True})
    assert state(c)["state"] == "busy" and holder(c) == "status"
    module.poll()   # nothing to read: the reporter's facts stay
    assert state(c)["state"] == "busy"


def test_the_widget_is_called_focus_and_keeps_its_id(builtin_client):
    names = {i["instance_id"]: i["name"] for i in builtin_client.get("/api/state").get_json()["instances"]}
    assert names["status"] == "Focus"
