import sys

import pytest

AUTH = {"Authorization": "Bearer secret"}
MEETING = {"title": "Design review", "ends_at": "2026-11-30T15:00:00-06:00"}
FOCUS_BLOCK = {"title": "Deep FOCUS time", "ends_at": "2026-11-30T15:00:00-06:00"}


@pytest.fixture
def status_mod(builtin_app):
    return sys.modules["foreground_widget_status"]


@pytest.mark.parametrize(
    "data,keywords,state,claim",
    [
        # A live mic is a meeting, on the calendar or not.
        ({"mic_live": True}, ["focus"], "meeting", True),
        ({"meeting": MEETING}, ["focus"], "meeting", True),
        ({"mic_live": None, "meeting": MEETING}, ["focus"], "meeting", True),
        ({"mic_live": True, "meeting": MEETING}, ["focus"], "meeting", True),
        # A calendar event with a focus word in its title is busy, whatever the mic says.
        ({"meeting": FOCUS_BLOCK}, ["focus"], "busy", True),
        ({"mic_live": False, "meeting": FOCUS_BLOCK}, ["focus"], "busy", True),
        ({"mic_live": True, "meeting": FOCUS_BLOCK}, ["focus"], "busy", True),
        ({"mic_live": False, "meeting": MEETING}, ["focus", "design"], "busy", True),
        ({"mic_live": False, "meeting": FOCUS_BLOCK}, [], "free", False),
        ({"meeting": FOCUS_BLOCK}, [], "meeting", True),
        ({"meeting": {"title": 5}}, ["focus"], "meeting", True),
        ({"meeting": FOCUS_BLOCK, "custom": {"text": "Back at 2", "manual": True, "take_screen": True}}, ["focus"], "busy", True),
        # A mic known to be off outranks the calendar: the meeting ended early, or was never joined.
        ({"mic_live": False, "meeting": MEETING}, ["focus"], "free", False),
        ({"mic_live": False, "meeting": MEETING, "custom": {"text": "focus"}}, ["focus"], "focus", True),
        ({"custom": {"text": "Deep FOCUS until 3"}}, ["focus"], "focus", True),
        ({"custom": {"text": "Back at 2"}}, ["focus"], "free", False),
        ({"timer": {"ends_at": "x", "paused": False}}, ["focus"], "free", False),
        ({"mic_live": True, "custom": {"text": "focus"}}, ["focus"], "meeting", True),
        ({"custom": {"text": "Heads down"}}, ["focus", "heads down"], "focus", True),
        ({}, ["focus"], "free", False),
        ([1, 2], ["focus"], "free", False),
        ({"custom": "focus"}, ["focus"], "free", False),
        ({"mic_live": "yes"}, ["focus"], "free", False),
        ({"custom": {"text": "focus"}}, [], "free", False),
        # Set by hand (the backend marks these): the status says itself whether to take the screen.
        ({"custom": {"text": "Back at 2", "manual": True, "take_screen": True}}, ["focus"], "focus", True),
        ({"custom": {"text": "Back at 2", "manual": True, "take_screen": False}}, ["focus"], "focus", False),
        ({"mic_live": True, "custom": {"text": "Back at 2", "manual": True, "take_screen": True}}, [], "meeting", True),
        ({"meeting": MEETING, "custom": {"text": "Back at 2", "manual": True}}, [], "meeting", True),
        ({"custom": {"text": "Back at 2", "manual": True}, "timer": {"manual": True}, "done": True}, [], "focus", False),
        ({"timer": {"ends_at": "x", "paused": False, "manual": True}, "done": True}, [], "timer", False),
        ({"done": True}, [], "done", False),
        ({"mic_live": False, "meeting": MEETING, "timer": {"manual": True}}, [], "timer", False),
        ({"custom": {"text": "focus"}}, ["", 5], "free", False),
    ],
)
def test_evaluate(status_mod, data, keywords, state, claim):
    r = status_mod.evaluate(data, keywords)
    assert (r["state"], r["claim"]) == (state, claim)


def test_evaluate_labels(status_mod):
    assert status_mod.evaluate({"mic_live": True}, ["focus"])["label"] == "IN A MEETING"
    assert status_mod.evaluate({"meeting": FOCUS_BLOCK}, ["focus"])["label"] == "BUSY"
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
    assert state(builtin_client)["state"] == "meeting"
    status_mod.clock = lambda: 1179.0
    assert state(builtin_client)["state"] == "meeting"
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
    told = [m for m in (sub.get(0.05) for _ in range(4)) if m and m.topic == "status"]
    assert [(m.event, m.data["state"]) for m in told] == [("state", "unknown")]
    assert holder(builtin_client) is None   # a screen taken on the reporter's word is given back


def test_malformed_data_is_accepted_and_treated_as_free(builtin_client):
    r = builtin_client.post("/api/events/status", json={"event": "status", "data": {"meeting": "yes", "custom": 5}}, headers=AUTH)
    assert r.status_code == 202 and holder(builtin_client) is None
    s = state(builtin_client)
    assert s["state"] == "free" and s["meeting"] is None and s["custom"] is None


def test_state_event_is_emitted_to_frontends(builtin_app, builtin_client):
    sub = builtin_app.extensions["foreground"].bus.subscribe()
    post(builtin_client, {"mic_live": True})
    msgs = [sub.get(0.1), sub.get(0.1), sub.get(0.1)]
    assert any(m and m.event == "state" and m.data["state"] == "meeting" for m in msgs)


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
    assert state(c)["state"] == "meeting" and holder(c) == "status"
    ha.answers[MIC]["state"] = "off"
    module.poll()
    assert state(c)["state"] == "free" and holder(c) is None


def test_the_busy_rule_comes_from_the_settings(ha_status):
    c, module, ha = ha_status(ha_config("{busy_entity: binary_sensor.mic, busy_match: none_of, busy_states: [Inactive]}"))
    ha.answers[MIC]["state"] = "Phillip's AirPods"
    module.poll()
    assert state(c)["state"] == "meeting"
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
        ("on", "status", "meeting"),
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


def focus_event(start="14:15", end="14:45", **extra):
    return dict({"summary": "Focus: writing", "start": {"dateTime": f"2026-11-30T{start}:00-06:00"},
                 "end": {"dateTime": f"2026-11-30T{end}:00-06:00"}}, **extra)


# A calendar event with a focus word in its title is busy, whatever the entity says.
@pytest.mark.parametrize("entity_state", ["on", "off", "unavailable"])
def test_a_focus_event_on_the_calendar_is_busy_whatever_the_entity_says(ha_status, entity_state):
    c, module, ha = ha_status()
    ha.answers[MIC]["state"] = entity_state
    ha.answers[WORK] = [focus_event()]
    module.poll()
    s = state(c)
    assert (s["state"], s["label"], s["meeting"]["title"]) == ("busy", "BUSY", "Focus: writing")
    assert holder(c) == "status"


def test_a_focus_event_behind_a_meeting_is_still_found(ha_status):
    c, module, ha = ha_status()
    ha.answers[WORK] = EVENTS + [focus_event()]   # "Design review" comes first and is also under way
    module.poll()
    s = state(c)
    assert s["state"] == "busy" and s["meeting"] == {"title": "Focus: writing", "ends_at": "2026-11-30T14:45:00-06:00"}


def test_a_focus_event_that_is_over_or_lasts_all_day_does_not_count(ha_status):
    c, module, ha = ha_status()
    ha.answers[WORK] = [
        {"summary": "Focus day", "start": {"date": "2026-11-30"}, "end": {"date": "2026-12-01"}},
        focus_event("13:00", "14:00"),
        focus_event("16:00", "17:00"),
    ]
    module.poll()
    s = state(c)
    assert s["state"] == "free" and holder(c) is None and s["next_meeting"]["title"] == "Focus: writing"


def test_the_focus_words_come_from_the_settings(ha_status):
    c, module, ha = ha_status(ha_config("{busy_entity: binary_sensor.mic, meeting_calendars: [calendar.work], focus_keywords: [review]}"))
    ha.answers[WORK] = EVENTS + [focus_event()]
    module.poll()
    s = state(c)
    assert s["state"] == "busy" and s["meeting"]["title"] == "Design review"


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
    assert state(c)["state"] == "meeting"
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
    assert s["state"] == "meeting" and s["meeting"]["title"] == "Design review"   # the last answer is kept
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
    assert told() == ["meeting"]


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
    assert state(c)["state"] == "meeting" and holder(c) == "status"
    module.poll()   # nothing to read: the reporter's facts stay
    assert state(c)["state"] == "meeting"


def test_the_widget_is_called_focus_and_keeps_its_id(builtin_client):
    names = {i["instance_id"]: i["name"] for i in builtin_client.get("/api/state").get_json()["instances"]}
    assert names["status"] == "Focus"


# -- set by hand: a status and a timer ----------------------------------------------


def manual(c):
    return c.get("/api/widgets/status/manual").get_json()


def set_status(c, **body):
    return c.post("/api/widgets/status/manual", json=body)


def timer(c, **body):
    return c.post("/api/widgets/status/timer", json=body)


@pytest.fixture
def by_hand(builtin_client, status_mod):
    """(client, module, a clock to move) with nothing set and no reporter."""
    now = [NOW]
    status_mod.clock = lambda: now[0]
    return builtin_client, status_mod, now


def test_nothing_is_set_by_hand_at_first(by_hand):
    c, _, _ = by_hand
    assert manual(c) == {"status": None, "timer": None, "done": False, "colors": ["warn", "good", "bad", "accent"]}


def test_a_status_set_by_hand_shows_and_takes_the_screen_until_it_is_cleared(by_hand, builtin_app):
    c, _, _ = by_hand
    r = set_status(c, text="  Deep work  ")
    assert r.status_code == 200 and r.get_json()["status"] == {"text": "Deep work", "color": "warn", "take_screen": True, "expires_at": None}
    s = state(c)
    assert (s["state"], s["label"], s["custom"]["text"]) == ("focus", "Deep work", "Deep work")
    assert holder(c) == "status"
    arbiter = builtin_app.extensions["foreground"].arbiter
    start = arbiter._clock()
    arbiter._clock = lambda: start + 100000
    assert holder(c) == "status"   # no reporter is needed to keep it
    assert c.delete("/api/widgets/status/manual").get_json()["status"] is None
    assert state(c)["state"] == "free" and holder(c) is None


def test_a_status_can_be_set_without_taking_the_screen(by_hand):
    c, _, _ = by_hand
    set_status(c, text="Back at 2", color="good", take_screen=False)
    s = state(c)
    assert (s["state"], s["label"], s["custom"]["color"]) == ("focus", "Back at 2", "good") and holder(c) is None


def test_a_status_is_cut_to_length_and_an_empty_one_clears(by_hand):
    c, _, _ = by_hand
    assert set_status(c, text="x" * 40).get_json()["status"]["text"] == "x" * 24
    assert set_status(c, text="   ").get_json()["status"] is None
    assert state(c)["state"] == "free"


def test_a_status_with_minutes_ends_on_its_own(by_hand):
    c, module, now = by_hand
    answer = set_status(c, text="Lunch", minutes=30).get_json()
    assert answer["status"]["expires_at"] == "2026-11-30T21:00:00+00:00"
    assert state(c)["custom"]["expires_at"] == "2026-11-30T21:00:00+00:00"
    now[0] = NOW + 1799
    module.tick()
    assert state(c)["state"] == "focus" and holder(c) == "status"
    now[0] = NOW + 1800
    module.tick()
    assert state(c)["state"] == "free" and holder(c) is None and manual(c)["status"] is None


@pytest.mark.parametrize("body", [
    [], {"text": 5}, {"text": "a", "color": "#ff0000"}, {"text": "a", "color": "amber"},
    {"text": "a", "minutes": 0}, {"text": "a", "minutes": -5}, {"text": "a", "minutes": "30"}, {"text": "a", "minutes": True},
    {"text": "a", "minutes": 10 ** 9}, {"text": "a", "take_screen": "yes"},
])
def test_a_malformed_status_is_refused_and_nothing_changes(by_hand, body):
    c, _, _ = by_hand
    r = c.post("/api/widgets/status/manual", json=body)
    assert r.status_code == 400 and "error" in r.get_json() and manual(c)["status"] is None


def test_busy_and_meetings_outrank_a_status_set_by_hand_and_it_returns_after(by_hand):
    c, _, _ = by_hand
    set_status(c, text="Deep work")
    post(c, {"mic_live": True})
    s = state(c)
    assert s["state"] == "meeting" and s["custom"]["text"] == "Deep work"
    post(c, {"mic_live": None, "meeting": MEETING})
    assert state(c)["state"] == "meeting"
    post(c, {"mic_live": False})
    assert state(c)["state"] == "focus" and holder(c) == "status"


def test_a_status_set_by_hand_replaces_a_reporters_custom_status(by_hand):
    c, _, _ = by_hand
    post(c, {"custom": {"text": "From the reporter"}})
    set_status(c, text="Mine", take_screen=False)
    assert state(c)["custom"]["text"] == "Mine"
    c.delete("/api/widgets/status/manual")
    assert state(c)["custom"]["text"] == "From the reporter"


def test_a_status_set_by_hand_still_shows_when_the_reporter_goes_quiet(by_hand):
    c, module, now = by_hand
    post(c, {"mic_live": True})
    set_status(c, text="Deep work")
    now[0] = NOW + 181
    module.check_contact()
    assert state(c)["state"] == "focus" and holder(c) == "status"
    c.delete("/api/widgets/status/manual")
    assert state(c)["state"] == "unknown" and holder(c) is None


def test_a_timer_counts_down_without_taking_the_screen(by_hand):
    c, _, now = by_hand
    answer = timer(c, action="start", seconds=900, label="  Tea ").get_json()["timer"]
    assert answer == {"label": "Tea", "duration": 900.0, "paused": False, "ends_at": "2026-11-30T20:45:00+00:00", "seconds_left": 900.0}
    s = state(c)
    assert (s["state"], s["label"]) == ("timer", "TIMER") and holder(c) is None
    assert s["timer"] == {"ends_at": "2026-11-30T20:45:00+00:00", "paused": False, "label": "Tea", "manual": True}
    now[0] = NOW + 100
    assert manual(c)["timer"]["seconds_left"] == 800.0


def test_a_timer_can_be_paused_resumed_and_stopped(by_hand):
    c, _, now = by_hand
    timer(c, action="start", seconds=600)
    now[0] = NOW + 100
    paused = timer(c, action="pause").get_json()["timer"]
    assert (paused["paused"], paused["ends_at"], paused["seconds_left"]) == (True, None, 500.0)
    assert state(c)["timer"] == {"ends_at": None, "paused": True, "label": "", "manual": True, "seconds_left": 500.0}
    now[0] = NOW + 1000
    assert manual(c)["timer"]["seconds_left"] == 500.0   # a paused timer does not move
    resumed = timer(c, action="resume").get_json()["timer"]
    assert (resumed["paused"], resumed["seconds_left"]) == (False, 500.0)
    assert state(c)["timer"]["ends_at"] == "2026-11-30T20:55:00+00:00"   # 1000 + 500 seconds after the start
    assert timer(c, action="stop").get_json()["timer"] is None
    assert state(c)["state"] == "free" and state(c)["timer"] is None


def test_pause_resume_and_stop_with_no_timer_change_nothing(by_hand):
    c, _, _ = by_hand
    for action in ("pause", "resume", "stop"):
        r = timer(c, action=action)
        assert r.status_code == 200 and r.get_json()["timer"] is None


@pytest.mark.parametrize("body", [
    [], {}, {"action": "explode"}, {"action": "start"}, {"action": "start", "seconds": 0}, {"action": "start", "seconds": 86401},
    {"action": "start", "seconds": "60"}, {"action": "start", "seconds": True}, {"action": "start", "seconds": 60, "label": 5},
])
def test_a_malformed_timer_is_refused(by_hand, body):
    c, _, _ = by_hand
    r = c.post("/api/widgets/status/timer", json=body)
    assert r.status_code == 400 and "error" in r.get_json() and manual(c)["timer"] is None


def test_a_finished_timer_reads_done_for_two_minutes(by_hand):
    c, module, now = by_hand
    timer(c, action="start", seconds=60)
    now[0] = NOW + 59
    module.tick()
    assert state(c)["state"] == "timer"
    now[0] = NOW + 60
    module.tick()
    assert (state(c)["state"], state(c)["label"]) == ("done", "DONE") and manual(c) | {"colors": None} == {"status": None, "timer": None, "done": True, "colors": None}
    now[0] = NOW + 179
    module.tick()
    assert state(c)["state"] == "done"
    now[0] = NOW + 180
    module.tick()
    assert state(c)["state"] == "free" and manual(c)["done"] is False


def test_starting_or_stopping_a_timer_ends_done(by_hand):
    c, module, now = by_hand
    timer(c, action="start", seconds=1)
    now[0] = NOW + 1
    module.tick()
    assert state(c)["state"] == "done"
    timer(c, action="start", seconds=60)
    assert state(c)["state"] == "timer" and manual(c)["done"] is False
    now[0] = NOW + 61
    module.tick()
    timer(c, action="stop")
    assert state(c)["state"] == "free"


def test_a_status_set_by_hand_outranks_the_timer_and_the_timer_stays_in_the_state(by_hand):
    c, _, _ = by_hand
    timer(c, action="start", seconds=600)
    set_status(c, text="Deep work")
    s = state(c)
    assert s["state"] == "focus" and s["timer"]["ends_at"] is not None


def test_changes_by_hand_reach_the_frontends_and_a_running_timer_is_not_repeated(by_hand, builtin_app):
    c, module, now = by_hand
    sub = builtin_app.extensions["foreground"].bus.subscribe()

    def told():
        return [m.data["state"] for m in (sub.get(0.05) for _ in range(4)) if m and m.topic == "status"]

    set_status(c, text="Deep work")
    assert told() == ["focus"]
    c.delete("/api/widgets/status/manual")
    timer(c, action="start", seconds=600)
    assert told() == ["free", "timer"]
    for second in (1, 2, 3):
        now[0] = NOW + second
        module.tick()
    assert told() == []   # the page counts down by itself


def test_what_was_set_by_hand_survives_a_restart(make_builtin_app, tmp_path):
    data = tmp_path / "kept"
    c = make_builtin_app(data_dir=data).test_client()
    module = sys.modules["foreground_widget_status"]
    module.clock = lambda: NOW
    set_status(c, text="Deep work", color="bad", minutes=60)
    timer(c, action="start", seconds=600, label="Tea")

    again = make_builtin_app(data_dir=data).test_client()
    module = sys.modules["foreground_widget_status"]
    module.clock = lambda: NOW + 10
    kept = manual(again)
    assert kept["status"] == {"text": "Deep work", "color": "bad", "take_screen": True, "expires_at": "2026-11-30T21:30:00+00:00"}
    assert (kept["timer"]["label"], kept["timer"]["seconds_left"]) == ("Tea", 590.0)
    assert state(again)["state"] == "focus" and holder(again) is None
    module.tick()   # the first tick after a restart takes the screen again
    assert holder(again) == "status"


@pytest.mark.parametrize("saved", ["not json", "[1, 2]", '{"status": {"text": 5}, "timer": {"ends_at": "soon"}, "timer_done_at": "x"}',
                                   '{"status": "x", "timer": {"remaining": -1}}'])
def test_a_saved_file_that_makes_no_sense_starts_with_nothing_set(make_builtin_app, tmp_path, saved):
    data = tmp_path / "kept"
    (data / "status").mkdir(parents=True)
    (data / "status" / "manual.json").write_text(saved)
    c = make_builtin_app(data_dir=data).test_client()
    assert manual(c)["status"] is None and manual(c)["timer"] is None and state(c)["state"] == "free"
    assert set_status(c, text="Deep work").status_code == 200   # and it can be written over


def test_clean_manual_keeps_what_is_sound(status_mod):
    kept = status_mod.clean_manual({
        "status": {"text": " Deep work ", "color": "pink", "expires_at": 5, "take_screen": 1},
        "timer": {"duration": 60, "ends_at": None, "remaining": 30, "label": 7},
        "timer_done_at": 12,
    })
    assert kept == {
        "status": {"text": "Deep work", "color": "warn", "expires_at": 5.0, "take_screen": False},
        "timer": {"duration": 60.0, "ends_at": None, "remaining": 30.0, "label": ""},
        "timer_done_at": 12.0,
    }
