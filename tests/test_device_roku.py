"""Roku TV controls on the control page: the connection, the client and the routes that proxy it."""
import io
import urllib.error

import pytest

from foreground import roku
from foreground.roku import Roku

ROKU = "connections:\n  roku: {url: '192.168.1.40'}\n"

DEVICE_INFO = b"""<?xml version="1.0" encoding="UTF-8" ?>
<device-info>
  <udn>28001240-0000-1000-8000-d8313456789a</udn>
  <vendor-name>TCL</vendor-name>
  <model-name>55R635</model-name>
  <friendly-device-name>Living Room TV</friendly-device-name>
  <is-tv>true</is-tv>
  <power-mode>PowerOn</power-mode>
</device-info>
"""

APPS = b"""<?xml version="1.0" encoding="UTF-8" ?>
<apps>
  <app id="tvinput.hdmi2" type="tvin" version="1.0.0">Turntable</app>
  <app id="tvinput.hdmi1" type="tvin" version="1.0.0">HDMI 1</app>
  <app id="tvinput.dtv" type="tvin" version="1.0.0">Live TV</app>
  <app id="12" type="appl" version="5.1.120">Netflix</app>
  <app id="2213" type="appl" version="7.0.0">Roku Media Player</app>
  <app id="562859" type="menu" version="1.0">Screensaver</app>
</apps>
"""

ACTIVE = b"""<?xml version="1.0" encoding="UTF-8" ?>
<active-app><app id="12" type="appl" version="5.1.120">Netflix</app></active-app>
"""

HOME = b"""<?xml version="1.0" encoding="UTF-8" ?>
<active-app><app>Roku</app></active-app>
"""


class FakeRoku:
    """Stands in for a Roku TV's ECP server on port 8060."""

    def __init__(self):
        self.answers = {"/query/device-info": DEVICE_INFO, "/query/apps": APPS, "/query/active-app": ACTIVE}
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        path = request.full_url.split(":8060", 1)[1]
        answer = self.answers.get(path, b"" if request.get_method() == "POST" else None)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b""))
        return io.BytesIO(answer)

    def posts(self):
        return [r.full_url.split(":8060", 1)[1] for r in self.requests if r.get_method() == "POST"]


@pytest.fixture
def tv(monkeypatch):
    fake = FakeRoku()
    monkeypatch.setattr(roku, "opener", fake)
    roku.forget()
    yield fake
    roku.forget()


def refused():
    return urllib.error.HTTPError("u", 403, "Forbidden", {}, io.BytesIO(b""))


# -- the client ---------------------------------------------------------------------


def test_the_address_assumes_port_8060_and_only_plain_http():
    assert Roku("192.168.1.40").base == "http://192.168.1.40:8060"
    assert Roku("http://tv.local:8061/").base == "http://tv.local:8061"
    with pytest.raises(ValueError):
        Roku("")


def test_ping_names_the_tv(tv):
    assert Roku("192.168.1.40").ping() == "Living Room TV"
    assert tv.requests[0].full_url == "http://192.168.1.40:8060/query/device-info"


def test_ping_falls_back_to_the_model_without_a_friendly_name(tv):
    tv.answers["/query/device-info"] = b"<device-info><model-name>55R635</model-name></device-info>"
    assert Roku("192.168.1.40").ping() == "55R635"


def test_ping_refuses_something_that_is_not_a_roku(tv):
    tv.answers["/query/device-info"] = b"<html><body>router</body></html>"
    with pytest.raises(ValueError):
        Roku("192.168.1.40").ping()


def test_state_reads_power_the_app_on_screen_and_the_sources(tv):
    state = Roku("192.168.1.40").state()
    assert state["name"] == "Living Room TV"
    assert state["power"] == "on"
    assert state["tv"] is True
    assert state["active"] == {"id": "12", "name": "Netflix"}
    # Inputs first, in HDMI order with Live TV last, then apps by name; menus and screensavers are left out.
    assert state["sources"] == [
        {"id": "tvinput.hdmi1", "name": "HDMI 1", "kind": "input"},
        {"id": "tvinput.hdmi2", "name": "Turntable", "kind": "input"},
        {"id": "tvinput.dtv", "name": "Live TV", "kind": "input"},
        {"id": "12", "name": "Netflix", "kind": "app"},
        {"id": "2213", "name": "Roku Media Player", "kind": "app"},
    ]


@pytest.mark.parametrize("mode, power", [("PowerOn", "on"), ("DisplayOff", "off"), ("Ready", "off"), ("Headless", "off"), ("Suspend", "off")])
def test_power_modes(tv, mode, power):
    tv.answers["/query/device-info"] = DEVICE_INFO.replace(b"PowerOn", mode.encode())
    assert Roku("192.168.1.40").state()["power"] == power


def test_the_home_screen_has_no_id(tv):
    tv.answers["/query/active-app"] = HOME
    assert Roku("192.168.1.40").state()["active"] == {"id": None, "name": "Roku"}


def test_the_source_list_is_asked_for_once_a_minute(tv, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(roku, "clock", lambda: now[0])
    client = Roku("192.168.1.40")
    client.state()
    client.state()
    assert sum(r.full_url.endswith("/query/apps") for r in tv.requests) == 1
    now[0] += 61
    client.state()
    assert sum(r.full_url.endswith("/query/apps") for r in tv.requests) == 2


def test_keys_and_launches_are_posted(tv):
    client = Roku("192.168.1.40")
    client.key("VolumeUp")
    client.launch("tvinput.hdmi2")
    assert tv.posts() == ["/keypress/VolumeUp", "/launch/tvinput.hdmi2"]


def test_only_known_keys_are_sent(tv):
    with pytest.raises(ValueError):
        Roku("192.168.1.40").key("Lit_a")
    with pytest.raises(ValueError):
        Roku("192.168.1.40").key("../launch/12")
    assert tv.requests == []


def test_explain_says_how_to_allow_control():
    assert "Control by mobile apps" in roku.explain(refused())


# -- the connection on the settings page --------------------------------------------------


def test_roku_is_a_connection_with_only_an_address(make_app, tv):
    view = make_app().test_client().get("/api/settings").get_json()
    entry = next(c for c in view["connections"] if c["id"] == "roku")
    assert [f["key"] for f in entry["fields"]] == ["url"]


def test_the_test_route_names_the_tv(make_app, tv):
    answer = make_app().test_client().post("/api/connections/roku/test", json={"url": "192.168.1.40"}).get_json()
    assert answer == {"ok": True, "error": None, "detail": "Living Room TV"}


def test_the_test_route_explains_an_unreachable_tv(make_app, tv):
    tv.answers["/query/device-info"] = urllib.error.URLError("timed out")
    answer = make_app().test_client().post("/api/connections/roku/test", json={"url": "192.168.1.40"}).get_json()
    assert answer["ok"] is False and "timed out" in answer["error"]


def test_a_saved_roku_is_listed_as_a_device_in_the_state(make_app, tv):
    assert make_app(config_text=ROKU).test_client().get("/api/state").get_json()["devices"] == ["roku"]


def test_no_devices_without_one_saved(make_app, tv):
    assert make_app().test_client().get("/api/state").get_json()["devices"] == []


def test_the_test_route_explains_a_refusal_in_roku_terms(make_app, tv):
    tv.answers["/query/device-info"] = refused()
    answer = make_app().test_client().post("/api/connections/roku/test", json={"url": "192.168.1.40"}).get_json()
    assert "Control by mobile apps" in answer["error"]


# -- the routes the panel uses ------------------------------------------------------------


def test_state_route(make_app, tv):
    answer = make_app(config_text=ROKU).test_client().get("/api/devices/roku/state").get_json()
    assert answer["ok"] is True and answer["power"] == "on" and answer["active"]["name"] == "Netflix"


def test_state_route_without_a_roku(make_app, tv):
    r = make_app().test_client().get("/api/devices/roku/state")
    assert r.status_code == 404 and tv.requests == []


def test_state_route_when_the_tv_cannot_be_reached(make_app, tv):
    tv.answers["/query/device-info"] = urllib.error.URLError("No route to host")
    answer = make_app(config_text=ROKU).test_client().get("/api/devices/roku/state").get_json()
    assert answer["ok"] is False and "No route to host" in answer["error"]


def test_key_route(make_app, tv):
    c = make_app(config_text=ROKU).test_client()
    assert c.post("/api/devices/roku/key", json={"key": "VolumeMute"}).get_json() == {"ok": True, "error": None}
    assert c.post("/api/devices/roku/key", json={"key": "Lit_x"}).status_code == 400
    assert c.post("/api/devices/roku/key", json={"key": 5}).status_code == 400
    assert tv.posts() == ["/keypress/VolumeMute"]


def test_key_route_explains_a_refusal(make_app, tv):
    tv.answers["/keypress/Home"] = refused()
    answer = make_app(config_text=ROKU).test_client().post("/api/devices/roku/key", json={"key": "Home"}).get_json()
    assert answer["ok"] is False and "Control by mobile apps" in answer["error"]


def test_power_route_sends_power_on_or_off(make_app, tv):
    c = make_app(config_text=ROKU).test_client()
    c.post("/api/devices/roku/power", json={"on": True})
    c.post("/api/devices/roku/power", json={"on": False})
    assert c.post("/api/devices/roku/power", json={"on": "yes"}).status_code == 400
    assert tv.posts() == ["/keypress/PowerOn", "/keypress/PowerOff"]


def test_launch_route_only_opens_what_the_tv_listed(make_app, tv):
    c = make_app(config_text=ROKU).test_client()
    assert c.post("/api/devices/roku/launch", json={"id": "tvinput.hdmi2"}).get_json()["ok"] is True
    assert c.post("/api/devices/roku/launch", json={"id": "999"}).status_code == 400
    assert c.post("/api/devices/roku/launch", json={"id": "../keypress/PowerOff"}).status_code == 400
    assert tv.posts() == ["/launch/tvinput.hdmi2"]


def test_routes_refuse_without_a_roku(make_app, tv):
    c = make_app().test_client()
    assert c.post("/api/devices/roku/key", json={"key": "Home"}).status_code == 404
    assert tv.requests == []
