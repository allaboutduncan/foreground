import json

import pytest

AUTH = {"Authorization": "Bearer secret"}  # the app fixture sets EVENT_TOKEN=secret


def holder(client):
    return client.get("/api/state").get_json()["focus"]["holder"]


def test_state_shape(client):
    s = client.get("/api/state").get_json()
    assert set(s) == {"theme", "appearance", "grid", "instances", "focus", "sleep", "problems", "devices", "boot_id"}
    assert s["devices"] == []
    assert s["grid"] == {"columns": 4, "rows": 3}
    assert (s["theme"], s["appearance"]) == ("dusk", "dark")
    assert s["focus"] == {"holder": None, "pinned": None, "claims": []}


def test_state_lists_every_instance_with_its_fields(make_app):
    c = make_app(config_text="widgets:\n  - {id: good-backend, col: 2, row: 1, width: 2}\n").test_client()
    instances = {i["instance_id"]: i for i in c.get("/api/state").get_json()["instances"]}
    assert set(instances) == {"good-backend", "scheduled", "bad-manifest", "bad-backend"}
    assert instances["good-backend"] == {
        "instance_id": "good-backend", "widget_id": "good-backend", "name": "Good Backend",
        "placed": True, "col": 2, "row": 1, "width": 2, "height": 1,
        "priority": 5, "status": "ok", "error": None, "control": {"label": "Controls"},
    }
    assert instances["bad-backend"]["status"] == "failed" and "RuntimeError" in instances["bad-backend"]["error"]


def test_event_accepted_and_claims_screen(client):
    r = client.post("/api/events/good-backend", json={"event": "ping", "data": {"n": 1}}, headers=AUTH)
    assert r.status_code == 202 and r.get_json() == {"ok": True}
    assert holder(client) == "good-backend"


def test_event_data_defaults_to_empty_object(client):
    assert client.post("/api/events/good-backend", json={"event": "other"}, headers=AUTH).status_code == 202


@pytest.mark.parametrize(
    "headers,path,kwargs,status",
    [
        ({}, "/api/events/good-backend", {"json": {"event": "ping"}}, 401),
        ({"Authorization": "Bearer wrong"}, "/api/events/good-backend", {"json": {"event": "ping"}}, 401),
        ({"Authorization": "secret"}, "/api/events/good-backend", {"json": {"event": "ping"}}, 401),
        (AUTH, "/api/events/nope", {"json": {"event": "ping"}}, 404),
        (AUTH, "/api/events/bad-backend", {"json": {"event": "ping"}}, 404),
        (AUTH, "/api/events/good-backend", {"data": "not json", "content_type": "application/json"}, 400),
        (AUTH, "/api/events/good-backend", {"json": {"data": {}}}, 400),
        (AUTH, "/api/events/good-backend", {"json": [1, 2]}, 400),
        (AUTH, "/api/events/good-backend", {"json": {"event": 5}}, 400),
        (AUTH, "/api/events/good-backend", {"json": {"event": "ping", "data": "text"}}, 400),
        (AUTH, "/api/events/good-backend", {"json": {"event": "ping", "data": {"x": "a" * 70000}}}, 413),
    ],
)
def test_event_api_rejects_bad_input(client, headers, path, kwargs, status):
    assert client.post(path, headers=headers, **kwargs).status_code == status
    assert holder(client) is None


def test_event_api_is_503_without_token(make_app):
    c = make_app(env={}).test_client()
    assert c.post("/api/events/good-backend", json={"event": "ping"}).status_code == 503
    assert c.get("/api/state").status_code == 200


def test_show_then_dismiss(client):
    assert client.post("/api/control/show", json={"instance_id": "good-backend"}).status_code == 200
    assert client.get("/api/state").get_json()["focus"]["pinned"] == "good-backend"
    assert client.post("/api/control/dismiss").status_code == 200
    assert holder(client) is None


def test_unknown_or_failed_instance_is_404(client):
    for instance_id in ("nope", "bad-backend"):
        for path in ("/api/control/show", "/api/focus/claim", "/api/focus/release"):
            assert client.post(path, json={"instance_id": instance_id}).status_code == 404
    assert client.get("/api/instances/nope/settings").status_code == 404
    assert client.post("/api/control/show", data="x").status_code == 404


def test_frontend_claim_and_release(client):
    client.post("/api/focus/claim", json={"instance_id": "good-backend"})
    assert holder(client) == "good-backend"
    client.post("/api/focus/release", json={"instance_id": "good-backend"})
    assert holder(client) is None


def test_instance_settings(client):
    r = client.get("/api/instances/good-backend/settings").get_json()
    assert r == {"instance_id": "good-backend", "widget_id": "good-backend", "settings": {"greeting": "hello"}}


def _data_messages(resp, count):
    out = []
    for chunk in resp.response:
        text = chunk.decode()
        if text.startswith("data: "):
            out.append(json.loads(text.removeprefix("data: ")))
            if len(out) == count:
                break
    return out


def test_stream_delivers_events_and_focus_changes(client):
    resp = client.get("/api/stream", buffered=False)
    assert resp.mimetype == "text/event-stream"
    client.post("/api/events/good-backend", json={"event": "ping", "data": {"n": 1}}, headers=AUTH)
    msgs = _data_messages(resp, 2)
    assert msgs[0] == {"topic": "good-backend", "event": "ping", "data": {"n": 1}}
    assert msgs[1]["topic"] == "core" and msgs[1]["event"] == "focus"
    assert msgs[1]["data"]["holder"] == "good-backend"
    resp.close()


def test_stream_subscription_is_closed_when_client_goes_away(app, client):
    bus = app.extensions["foreground"].bus
    resp = client.get("/api/stream", buffered=False)
    next(resp.response)
    assert bus.subscriber_count == 1
    resp.close()
    assert bus.subscriber_count == 0


def test_backend_blueprint_is_mounted(client):
    assert client.get("/api/widgets/good-backend/hello").get_json() == {"hello": "world"}


def test_expired_claims_are_not_reported_as_holding(app, client):
    arbiter = app.extensions["foreground"].arbiter
    arbiter.claim("good-backend", 5, ttl=-1)  # already past its limit
    assert holder(client) is None


def test_state_carries_a_boot_id_that_changes_per_start(make_app):
    first = make_app().test_client().get("/api/state").get_json()["boot_id"]
    second = make_app().test_client().get("/api/state").get_json()["boot_id"]
    assert isinstance(first, str) and first and first != second


def test_backend_whose_routes_cannot_be_registered_fails_alone(make_app, tmp_widget):
    from tests.conftest import FIXTURE_WIDGETS

    folder = tmp_widget("dup-routes", "id: dup-routes\nname: Dup Routes\n")
    (folder / "backend.py").write_text(
        "def setup(ctx):\n"
        "    @ctx.blueprint.get('/a')\n"
        "    def view():\n        return 'a'\n"
        "    def view():\n        return 'b'\n"
        "    ctx.blueprint.get('/b')(view)\n"
    )
    c = make_app(widget_dirs=[FIXTURE_WIDGETS, folder.parent]).test_client()
    instances = {i["instance_id"]: i for i in c.get("/api/state").get_json()["instances"]}
    assert instances["dup-routes"]["status"] == "failed" and instances["dup-routes"]["error"]
    assert instances["good-backend"]["status"] == "ok"
    assert c.get("/api/widgets/good-backend/hello").status_code == 200


def test_state_says_which_widgets_have_a_control_panel(client):
    panels = {i["instance_id"]: i["control"] for i in client.get("/api/state").get_json()["instances"]}
    assert panels["good-backend"] == {"label": "Controls"} and panels["scheduled"] is None
    assert panels["bad-backend"] is None


# -- sleep --------------------------------------------------------------------

SLEEPY = "sleep:\n  show: logo\n  times:\n    - {start: '22:30', end: '07:00'}\nwidgets:\n  - {id: good-backend, col: 1, row: 1}\n"


def sleep_state(client):
    return client.get("/api/state").get_json()["sleep"]


def test_state_reports_sleep(make_app, sleep_clock):
    sleep_clock.set("2026-12-04 23:00")
    assert sleep_state(make_app(config_text=SLEEPY).test_client()) == {"asleep": True, "show": "logo", "until": "07:00"}
    sleep_clock.set("2026-12-04 12:00")
    assert sleep_state(make_app(config_text=SLEEPY).test_client()) == {"asleep": False, "show": "logo", "until": None}


def test_wake_wakes_until_the_next_start(make_app, sleep_clock):
    sleep_clock.set("2026-12-04 23:00")
    c = make_app(config_text=SLEEPY).test_client()
    r = c.post("/api/control/wake")
    assert r.status_code == 200 and r.get_json() == {"ok": True}
    assert sleep_state(c)["asleep"] is False
    sleep_clock.set("2026-12-05 22:30")
    assert sleep_state(c)["asleep"] is True


def test_sleep_changes_are_published(make_app, sleep_clock):
    sleep_clock.set("2026-12-04 22:00")
    app = make_app(config_text=SLEEPY)
    fg = app.extensions["foreground"]
    subscription = fg.bus.subscribe()
    sleep_clock.set("2026-12-04 22:30")
    fg.sleep.tick()
    message = subscription.get(1)
    assert (message.topic, message.event, message.data) == ("core", "sleep", {"asleep": True, "show": "logo", "until": "07:00"})


def test_a_sleep_start_drops_a_show_pin_but_not_a_claim(make_app, sleep_clock):
    sleep_clock.set("2026-12-04 22:00")
    app = make_app(config_text=SLEEPY)
    fg, c = app.extensions["foreground"], app.test_client()
    c.post("/api/control/show", json={"instance_id": "good-backend"})
    assert fg.arbiter.snapshot()["pinned"] == "good-backend"
    sleep_clock.set("2026-12-04 22:30")
    fg.sleep.tick()
    assert fg.arbiter.snapshot()["pinned"] is None

    sleep_clock.set("2026-12-05 22:00")
    fg.sleep.tick()
    fg.arbiter.claim("good-backend", 50)
    sleep_clock.set("2026-12-05 22:30")
    fg.sleep.tick()
    assert fg.arbiter.holder() == "good-backend"


def test_a_show_pressed_during_sleep_stays(make_app, sleep_clock):
    sleep_clock.set("2026-12-04 23:00")
    app = make_app(config_text=SLEEPY)
    fg, c = app.extensions["foreground"], app.test_client()
    c.post("/api/control/show", json={"instance_id": "good-backend"})
    fg.sleep.tick()
    fg.sleep.tick()
    assert fg.arbiter.snapshot()["pinned"] == "good-backend"

