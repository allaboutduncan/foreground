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


def test_unknown_before_first_event_and_after_lost_contact(builtin_client, status_mod):
    assert state(builtin_client)["state"] == "unknown" and state(builtin_client)["label"] == "UNKNOWN"
    status_mod.clock = lambda: 1000.0
    post(builtin_client, {"mic_live": True})
    assert state(builtin_client)["state"] == "busy"
    status_mod.clock = lambda: 1179.0
    assert state(builtin_client)["state"] == "busy"
    status_mod.clock = lambda: 1181.0
    assert state(builtin_client)["state"] == "unknown"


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
