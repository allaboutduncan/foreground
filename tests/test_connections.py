"""App-level connections: one address and token that any widget can use."""
import io
import json
import socket
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from foreground import connections
from foreground.config import load_config
from foreground.connections import HomeAssistant

HA = "connections:\n  home_assistant: {url: 'http://ha.local:8123', token: abc}\n"


# -- the address ---------------------------------------------------------------


@pytest.mark.parametrize("address, expected", [
    ("ha.local", "http://ha.local:8123"),
    ("192.168.1.9:8124", "http://192.168.1.9:8124"),
    ("https://ha.example.com/", "https://ha.example.com"),
    ("http://ha.local", "http://ha.local"),
    ("  ", None),
])
def test_base_url(address, expected):
    assert connections.base_url(address, 8123) == expected


@pytest.mark.parametrize("address", ["ftp://ha.local", "http://", "javascript:alert(1)"])
def test_base_url_refuses_what_is_not_an_address(address):
    with pytest.raises(ValueError):
        connections.base_url(address, 8123)


# -- the client ----------------------------------------------------------------


def test_get_sends_the_token_and_reads_json(ha):
    ha.answers["/api/"] = {"message": "API running."}
    assert HomeAssistant("ha.local", "abc").get("/api/") == {"message": "API running."}
    request = ha.requests[0]
    assert request.full_url == "http://ha.local:8123/api/"
    assert request.get_header("Authorization") == "Bearer abc"


def test_state_returns_the_entity_or_none_when_it_does_not_exist(ha):
    ha.answers["/api/states/binary_sensor.mic"] = {"entity_id": "binary_sensor.mic", "state": "on"}
    client = HomeAssistant("ha.local", "abc")
    assert client.state("binary_sensor.mic")["state"] == "on"
    assert client.state("binary_sensor.gone") is None


def test_state_lets_other_failures_through(ha):
    ha.answers["/api/states/x.y"] = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
    with pytest.raises(urllib.error.HTTPError):
        HomeAssistant("ha.local", "abc").state("x.y")


def test_calendar_events_asks_for_the_window_and_normalises_each_shape(ha):
    ha.answers["/api/calendars/calendar.work"] = [
        {"summary": "Sprint", "start": {"dateTime": "2026-12-01T10:00:00-06:00"}, "end": {"dateTime": "2026-12-01T10:30:00-06:00"}},
        {"summary": "Holiday", "start": {"date": "2026-12-02"}, "end": {"date": "2026-12-03"}},
        {"summary": "Bare", "start": "2026-12-01T12:00:00+00:00", "end": "2026-12-01T13:00:00+00:00"},
        {"summary": "Backwards", "start": {"dateTime": "2026-12-01T15:00:00+00:00"}, "end": {"dateTime": "2026-12-01T15:00:00+00:00"}},
        {"summary": "No times"},
        "nonsense",
    ]
    start = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)
    events = HomeAssistant("ha.local", "abc").calendar_events("calendar.work", start, start + timedelta(hours=36))
    url = ha.requests[0].full_url
    assert "start=2026-12-01T08%3A00%3A00%2B00%3A00" in url and "end=2026-12-02T20%3A00%3A00%2B00%3A00" in url
    assert [e["title"] for e in events] == ["Sprint", "Holiday", "Bare", "Backwards"]
    sprint, holiday, bare, backwards = events
    assert (sprint["start"], sprint["end"], sprint["all_day"]) == ("2026-12-01T10:00:00-06:00", "2026-12-01T10:30:00-06:00", False)
    assert holiday["all_day"] is True
    day_start, day_end = datetime.fromisoformat(holiday["start"]), datetime.fromisoformat(holiday["end"])
    assert day_start.tzinfo is not None and (day_start.hour, day_start.day, day_end.day) == (0, 2, 3)
    assert bare["all_day"] is False
    assert datetime.fromisoformat(backwards["end"]) - datetime.fromisoformat(backwards["start"]) == timedelta(minutes=30)


def test_calendar_events_refuses_an_answer_that_is_not_a_list(ha):
    ha.answers["/api/calendars/calendar.work"] = {"message": "nope"}
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        HomeAssistant("ha.local", "abc").calendar_events("calendar.work", now, now)


def test_entity_ids_cannot_change_the_path(ha):
    ha.answers["/api/states/..%2Fconfig"] = {"state": "leak"}
    HomeAssistant("ha.local", "abc").state("../config")
    assert ha.requests[0].full_url == "http://ha.local:8123/api/states/..%2Fconfig"


# -- foreground.yaml -----------------------------------------------------------


def test_config_reads_a_connection(write_config, manifests):
    cfg = load_config(write_config(HA), manifests, env={})
    assert cfg.problems == () and cfg.connections == {"home_assistant": {"url": "http://ha.local:8123", "token": "abc"}}


def test_config_without_connections_has_none(write_config, manifests):
    assert load_config(write_config("widgets: []\n"), manifests, env={}).connections == {}


@pytest.mark.parametrize("text, needle", [
    ("connections: nope\n", "connections: must be a mapping"),
    ("connections:\n  home_assistant: nope\n", "home_assistant: must be a mapping"),
    ("connections:\n  home_assistant: {url: 5}\n", "home_assistant: 'url' must be text"),
    ("connections:\n  carrier_pigeon: {url: a}\n", "unknown connection 'carrier_pigeon'"),
])
def test_a_bad_connection_is_a_problem_not_a_crash(write_config, manifests, text, needle):
    cfg = load_config(write_config(text), manifests, env={})
    assert cfg.connections == {} and any(needle in p for p in cfg.problems)


# -- ctx.connection ------------------------------------------------------------


def test_ctx_connection_is_none_until_it_is_set_up(make_registry, write_config):
    from foreground.context import WidgetContext

    reg = make_registry(config=write_config("widgets: []\n"))
    assert WidgetContext(reg, "good-backend").connection("home_assistant") is None


def test_ctx_connection_needs_both_address_and_token(make_registry, write_config):
    from foreground.context import WidgetContext

    reg = make_registry(config=write_config("connections:\n  home_assistant: {url: ha.local}\n"))
    assert WidgetContext(reg, "good-backend").connection("home_assistant") is None


def test_ctx_connection_gives_a_client_and_follows_saved_changes(make_registry, write_config, ha):
    from foreground.context import WidgetContext

    path = write_config(HA)
    reg = make_registry(config=path)
    ctx = WidgetContext(reg, "good-backend")
    ha.answers["/api/"] = {"message": "API running."}
    ctx.connection("home_assistant").ping()
    assert ha.requests[0].full_url == "http://ha.local:8123/api/"
    path.write_text(HA.replace("ha.local", "other.local"))
    reg.reload_config()
    ctx.connection("home_assistant").ping()
    assert ha.requests[1].full_url == "http://other.local:8123/api/"


def test_ctx_connection_unknown_name_is_none(make_registry, write_config):
    from foreground.context import WidgetContext

    reg = make_registry(config=write_config(HA))
    assert WidgetContext(reg, "good-backend").connection("carrier_pigeon") is None


# -- the settings API ----------------------------------------------------------


def view_of(client):
    return {c["id"]: c for c in client.get("/api/settings").get_json()["connections"]}


def fields_of(connection):
    return {f["key"]: f for f in connection["fields"]}


def test_settings_view_lists_the_connection_without_its_token(make_app):
    c = make_app(config_text=HA).test_client()
    fields = fields_of(view_of(c)["home_assistant"])
    assert fields["url"]["value"] == "http://ha.local:8123"
    assert fields["token"]["secret"] is True and fields["token"]["set"] is True and fields["token"]["value"] == ""
    assert "abc" not in c.get("/api/settings").get_data(as_text=True)


def test_settings_view_when_nothing_is_set_up(make_app):
    fields = fields_of(view_of(make_app().test_client())["home_assistant"])
    assert fields["url"]["value"] == "" and fields["token"]["set"] is False


def saved_file(app):
    return yaml.safe_load((app.extensions["foreground"].registry.config_path).read_text())


def test_saving_a_connection_writes_it_and_applies_it(make_app):
    app = make_app()
    c = app.test_client()
    r = c.put("/api/settings", json={"widgets": [], "connections": {"home_assistant": {"url": "ha.local", "token": "abc"}}})
    assert r.status_code == 200
    assert saved_file(app)["connections"] == {"home_assistant": {"url": "ha.local", "token": "abc"}}
    assert app.extensions["foreground"].registry.config.connections["home_assistant"]["token"] == "abc"


def test_saving_with_an_empty_token_keeps_the_stored_one(make_app):
    app = make_app(config_text=HA)
    c = app.test_client()
    c.put("/api/settings", json={"widgets": [], "connections": {"home_assistant": {"url": "http://ha.local:8123", "token": ""}}})
    assert saved_file(app)["connections"]["home_assistant"]["token"] == "abc"


def test_saving_without_connections_leaves_them_alone(make_app):
    app = make_app(config_text=HA)
    app.test_client().put("/api/settings", json={"widgets": []})
    assert saved_file(app)["connections"]["home_assistant"] == {"url": "http://ha.local:8123", "token": "abc"}


def test_a_new_address_does_not_inherit_the_old_token(make_app):
    # Otherwise anyone on the network could point the connection at their own server and be sent the token.
    app = make_app(config_text=HA)
    c = app.test_client()
    c.put("/api/settings", json={"widgets": [], "connections": {"home_assistant": {"url": "http://evil.local", "token": ""}}})
    assert saved_file(app)["connections"]["home_assistant"] == {"url": "http://evil.local", "token": ""}


def test_a_bad_address_is_refused_and_nothing_is_saved(make_app):
    app = make_app(config_text=HA)
    r = app.test_client().put("/api/settings", json={"widgets": [], "connections": {"home_assistant": {"url": "ftp://x", "token": "t"}}})
    assert r.status_code == 400 and any("home_assistant" in p for p in r.get_json()["problems"])
    assert saved_file(app)["connections"]["home_assistant"]["url"] == "http://ha.local:8123"


def test_malformed_connections_in_the_body_are_refused(make_app):
    c = make_app().test_client()
    assert c.put("/api/settings", json={"widgets": [], "connections": []}).status_code == 400
    assert c.put("/api/settings", json={"widgets": [], "connections": {"home_assistant": {"url": 5}}}).status_code == 400


def test_an_unknown_connection_in_the_file_does_not_block_saving(make_app):
    app = make_app(config_text="connections:\n  carrier_pigeon: {url: a}\n")
    assert app.test_client().put("/api/settings", json={"widgets": []}).status_code == 200
    assert "connections" not in saved_file(app)


# -- the Test button -----------------------------------------------------------


def test_the_test_route_tries_the_saved_connection(make_app, ha):
    ha.answers["/api/"] = {"message": "API running."}
    r = make_app(config_text=HA).test_client().post("/api/connections/home_assistant/test", json={})
    assert r.get_json() == {"ok": True, "error": None, "detail": None}
    assert ha.requests[0].get_header("Authorization") == "Bearer abc"


def test_the_test_route_tries_what_was_typed_before_it_is_saved(make_app, ha):
    ha.answers["/api/"] = {"message": "API running."}
    r = make_app().test_client().post("/api/connections/home_assistant/test", json={"url": "new.local", "token": "typed"})
    assert r.get_json()["ok"] is True
    assert ha.requests[0].full_url == "http://new.local:8123/api/" and ha.requests[0].get_header("Authorization") == "Bearer typed"


def test_the_test_route_never_sends_the_saved_token_to_another_address(make_app, ha):
    r = make_app(config_text=HA).test_client().post("/api/connections/home_assistant/test", json={"url": "evil.local", "token": ""})
    assert r.get_json()["ok"] is False and "token" in r.get_json()["error"].lower()
    assert ha.requests == []


def test_the_test_route_explains_a_refused_token(make_app, ha):
    ha.answers["/api/"] = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
    answer = make_app(config_text=HA).test_client().post("/api/connections/home_assistant/test", json={}).get_json()
    assert answer["ok"] is False and "token" in answer["error"].lower()


def test_the_test_route_reports_what_is_not_set_up_or_unknown(make_app, ha):
    c = make_app().test_client()
    assert c.post("/api/connections/home_assistant/test", json={}).get_json()["ok"] is False
    assert c.post("/api/connections/carrier_pigeon/test", json={}).status_code == 404


# -- listing entities, for the pickers on the settings page -------------------------

STATES = [
    {"entity_id": "calendar.work", "state": "off", "attributes": {"friendly_name": "Work"}},
    {"entity_id": "light.desk", "state": "on", "attributes": {"friendly_name": "Desk"}},
    {"entity_id": "calendar.family", "state": "on", "attributes": {"friendly_name": "family"}},
    {"entity_id": "calendar.bare", "state": "off"},
    {"entity_id": "calendar_fake.x", "state": "off", "attributes": {}},
    {"entity_id": 5}, "nonsense",
]


def test_entities_lists_one_domain_by_name(ha):
    ha.answers["/api/states"] = STATES
    assert HomeAssistant("ha.local", "abc").entities("calendar") == [
        {"id": "calendar.bare", "name": "calendar.bare"},
        {"id": "calendar.family", "name": "family"},
        {"id": "calendar.work", "name": "Work"},
    ]


def test_entities_refuses_an_answer_that_is_not_a_list(ha):
    ha.answers["/api/states"] = {"message": "nope"}
    with pytest.raises(ValueError):
        HomeAssistant("ha.local", "abc").entities("calendar")


def test_the_entities_route_lists_what_the_saved_connection_has(make_app, ha):
    ha.answers["/api/states"] = STATES
    answer = make_app(config_text=HA).test_client().get("/api/connections/home_assistant/entities?domain=calendar").get_json()
    assert answer["ok"] is True and answer["error"] is None
    assert [e["id"] for e in answer["entities"]] == ["calendar.bare", "calendar.family", "calendar.work"]
    assert ha.requests[0].get_header("Authorization") == "Bearer abc"


def test_the_entities_route_says_when_the_connection_is_not_set_up(make_app, ha):
    answer = make_app().test_client().get("/api/connections/home_assistant/entities?domain=calendar").get_json()
    assert answer["ok"] is False and answer["entities"] == [] and "Home Assistant" in answer["error"] and ha.requests == []


def test_the_entities_route_explains_a_failure(make_app, ha):
    ha.answers["/api/states"] = urllib.error.HTTPError("u", 401, "Unauthorized", {}, io.BytesIO(b""))
    answer = make_app(config_text=HA).test_client().get("/api/connections/home_assistant/entities?domain=calendar").get_json()
    assert answer["ok"] is False and "token" in answer["error"].lower()


def test_the_entities_route_wants_a_plain_domain_and_a_known_connection(make_app, ha):
    c = make_app(config_text=HA).test_client()
    assert c.get("/api/connections/home_assistant/entities").status_code == 400
    assert c.get("/api/connections/home_assistant/entities?domain=../x").status_code == 400
    assert c.get("/api/connections/carrier_pigeon/entities?domain=calendar").status_code == 404


# -- the MQTT broker -----------------------------------------------------------------


@pytest.fixture
def mqtt_broker():
    from .mqtt_fake import FakeBroker

    with FakeBroker(credentials=("mqtt_user", "pw")) as fake:
        yield fake


def test_mqtt_needs_only_an_address():
    client = connections.build("mqtt", {"url": "192.168.68.82"})
    assert (client.host, client.port, client.user, client.password, client.prefix) == ("192.168.68.82", 1883, None, None, "homeassistant")
    client = connections.build("mqtt", {"url": "broker.local:1884", "user": "u", "password": "p", "prefix": "/ha/"})
    assert (client.host, client.port, client.user, client.password, client.prefix) == ("broker.local", 1884, "u", "p", "ha")
    assert connections.build("mqtt", {"url": "", "user": "u"}) is None


def test_mqtt_is_on_the_settings_page_with_a_write_only_password(make_app, mqtt_broker):
    c = make_app(config_text="connections:\n  mqtt: {url: '127.0.0.1', user: mqtt_user, password: hunter2}\n").test_client()
    mqtt = view_of(c)["mqtt"]
    fields = fields_of(mqtt)
    assert mqtt["name"] == "MQTT broker" and list(fields) == ["url", "user", "password", "prefix"]
    assert fields["password"]["secret"] is True and fields["password"]["set"] is True and fields["password"]["value"] == ""
    assert [key for key, field in fields.items() if field["required"]] == ["url"]
    assert "hunter2" not in c.get("/api/settings").get_data(as_text=True)


def test_mqtt_keeps_its_password_only_for_the_same_address(make_app):
    app = make_app(config_text="connections:\n  mqtt: {url: '127.0.0.1', user: mqtt_user, password: hunter2}\n")
    c = app.test_client()
    c.put("/api/settings", json={"widgets": [], "connections": {"mqtt": {"url": "127.0.0.1", "user": "mqtt_user", "password": ""}}})
    assert saved_file(app)["connections"]["mqtt"]["password"] == "hunter2"
    c.put("/api/settings", json={"widgets": [], "connections": {"mqtt": {"url": "evil.local", "user": "mqtt_user", "password": ""}}})
    assert saved_file(app)["connections"]["mqtt"]["password"] == ""


def test_the_test_route_signs_in_to_an_mqtt_broker(make_app, mqtt_broker):
    c = make_app().test_client()
    test = lambda **body: c.post("/api/connections/mqtt/test", json=body).get_json()
    assert test(url=f"127.0.0.1:{mqtt_broker.port}", user="mqtt_user", password="pw") == {"ok": True, "error": None, "detail": None}
    refused = test(url=f"127.0.0.1:{mqtt_broker.port}", user="mqtt_user", password="wrong")
    assert refused["ok"] is False and "refused" in refused["error"]
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        closed = spare.getsockname()[1]
    unreachable = test(url=f"127.0.0.1:{closed}")
    assert unreachable["ok"] is False and "Could not reach" in unreachable["error"]
    assert test(url="")["ok"] is False


def test_the_mqtt_test_uses_the_stored_password_for_the_same_address(make_app, mqtt_broker):
    app = make_app(config_text=f"connections:\n  mqtt: {{url: '127.0.0.1:{mqtt_broker.port}', user: mqtt_user, password: pw}}\n")
    answer = app.test_client().post("/api/connections/mqtt/test", json={"url": f"127.0.0.1:{mqtt_broker.port}", "user": "mqtt_user", "password": ""})
    assert answer.get_json() == {"ok": True, "error": None, "detail": None}


def test_render_posts_a_template_and_returns_the_text(ha):
    from tests.conftest import Raw

    ha.answers["/api/template"] = Raw(b'[{"id": "camera.door"}]')
    assert HomeAssistant("ha.local", "abc").render("{{ 1 }}") == '[{"id": "camera.door"}]'
    request = ha.requests[0]
    assert request.get_method() == "POST" and request.full_url == "http://ha.local:8123/api/template"
    assert json.loads(request.data) == {"template": "{{ 1 }}"}
    assert request.get_header("Authorization") == "Bearer abc"
    assert request.get_header("Content-type") == "application/json"


def test_image_fetches_a_camera_picture_with_the_token(ha):
    from tests.conftest import Raw

    ha.answers["/api/camera_proxy/camera.front_door"] = Raw(b"\xff\xd8jpeg", "image/jpeg")
    body, kind = HomeAssistant("ha.local", "abc").image("camera.front_door")
    assert (body, kind) == (b"\xff\xd8jpeg", "image/jpeg")
    assert ha.requests[0].get_header("Authorization") == "Bearer abc"


def test_image_refuses_what_is_not_a_picture_or_too_large(ha, monkeypatch):
    from foreground import connections
    from tests.conftest import Raw

    ha.answers["/api/camera_proxy/camera.a"] = Raw(b"<html>", "text/html")
    with pytest.raises(ValueError):
        HomeAssistant("ha.local", "abc").image("camera.a")
    monkeypatch.setattr(connections, "MAX_IMAGE_BYTES", 4)
    ha.answers["/api/camera_proxy/camera.b"] = Raw(b"12345", "image/jpeg")
    with pytest.raises(ValueError):
        HomeAssistant("ha.local", "abc").image("camera.b")
