"""The Lights widget: colours MQTT lights (govee2mqtt) from the cover of what is playing, and puts them back."""
import io
import socket
import time
import sys
from pathlib import Path

import pytest
from PIL import Image

from foreground.context import WidgetContext

from .mqtt_fake import FakeBroker, FakeGovee, wait_for

AUTH = {"Authorization": "Bearer secret"}
ROOT = "/api/widgets/lights"
RED_COVER = "https://covers.example/red.png"
BLUE_COVER = "https://covers.example/blue.png"
DESK = {"name": "Desk Lamp", "room": "Office", "state": {"state": "ON", "color_mode": "rgb", "color": {"r": 10, "g": 200, "b": 30}, "brightness": 40, "effect": None}}
SHELF = {"name": "Shelf Bar", "state": {"state": "ON", "color_mode": "color_temp", "color_temp": 370, "brightness": 70, "effect": None}}
HALL = {"name": "Hall Strip", "state": {"state": "OFF"}}


def cover(base, patch=None, size=60):
    """A PNG of one colour, with an optional block of another over a sixth of it."""
    image = Image.new("RGB", (size, size), base)
    if patch:
        image.paste(patch, (0, 0, size, size // 6))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class Covers:
    """Stands in for the internet: answers cover addresses with pictures, records what was asked."""

    def __init__(self, pictures):
        self.pictures = pictures
        self.asked = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.asked.append(url)
        if url not in self.pictures:
            raise OSError("unreachable")
        return io.BytesIO(self.pictures[url])


# -- colour -----------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def lights_module():
    import importlib.util

    path = Path(__file__).parent.parent / "foreground" / "widgets" / "lights" / "backend.py"
    spec = importlib.util.spec_from_file_location("lights_backend_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def colour(module, data):
    return module.pick(module.palette(data))


def test_the_most_common_colour_wins_at_full_strength(lights_module):
    rgb, how = colour(lights_module, cover((120, 20, 20), patch=(20, 20, 200)))
    assert how == "dominant" and rgb[0] == 255 and rgb[1] < 60 and rgb[2] < 60


@pytest.mark.parametrize("base", [(0, 0, 0), (255, 255, 255), (128, 128, 128), (20, 22, 24)])
def test_a_black_white_or_grey_cover_takes_its_most_vivid_colour(lights_module, base):
    rgb, how = colour(lights_module, cover(base, patch=(240, 140, 0)))
    assert how == "vivid" and rgb[0] == 255 and 100 < rgb[1] < 190 and rgb[2] < 40


def test_the_most_vivid_beats_a_larger_dull_colour(lights_module):
    image = Image.new("RGB", (60, 60), (0, 0, 0))
    image.paste((120, 100, 90), (0, 0, 60, 20))     # a third, brownish grey-ish
    image.paste((0, 200, 255), (0, 50, 60, 60))     # a sixth, vivid cyan
    out = io.BytesIO()
    image.save(out, "PNG")
    rgb, how = colour(lights_module, out.getvalue())
    assert how == "vivid" and rgb[2] == 255 and rgb[0] < 40


def test_a_cover_with_no_colour_at_all_gives_warm_white(lights_module):
    assert colour(lights_module, cover((0, 0, 0), patch=(200, 200, 200))) == (lights_module.FALLBACK, "fallback")


def test_a_jpeg_works_too(lights_module):
    out = io.BytesIO()
    Image.new("RGB", (300, 300), (30, 90, 160)).save(out, "JPEG")
    rgb, how = colour(lights_module, out.getvalue())
    assert how == "dominant" and rgb[2] == 255


def test_discovery_keeps_colour_lights_with_state_and_drops_segments(lights_module):
    import json

    govee = FakeGovee.__new__(FakeGovee)
    govee.lights = {"AB12": {"name": "Desk Lamp", "state": {}, "room": "Office"}}
    config = FakeGovee.config(govee, "AB12")
    found = lights_module.parse_config(json.dumps(config).encode())
    assert found["id"] == "gv2mqtt-AB12" and found["name"] == "Desk Lamp" and found["area"] == "Office"
    assert (found["command"], found["state_topic"]) == ("gv2mqtt/light/AB12/command", "gv2mqtt/light/AB12/state")
    segment = {**config, "unique_id": "gv2mqtt-AB12-0", "name": "Segment 001", "optimistic": True}
    assert lights_module.parse_config(json.dumps(segment).encode()) is None
    assert lights_module.parse_config(json.dumps({**config, "schema": "default"}).encode()) is None
    assert lights_module.parse_config(json.dumps({**config, "supported_color_modes": ["brightness"]}).encode()) is None
    assert lights_module.parse_config(json.dumps({**config, "state_topic": None}).encode()) is None
    assert lights_module.parse_config(b"not json") is None


def test_putting_back(lights_module):
    plan = lights_module.restore_plan
    on = {"state": "ON"}
    assert plan({"color_mode": "rgb", "color": {"r": 1, "g": 2, "b": 3}}, on) == ("fade", (1, 2, 3))
    assert plan({"color_mode": "color_temp", "color_temp": 370, "color": {"r": 1, "g": 2, "b": 3}}, on) == ("send", {"state": "ON", "color_temp": 370})
    assert plan({"color_mode": "rgb", "color": {"r": 1, "g": 2, "b": 3}, "effect": "Sunrise"}, on) == ("send", {"state": "ON", "effect": "Sunrise"})
    assert plan({"color_mode": "rgb", "color": {"r": 1, "g": 2, "b": 3}}, {"state": "OFF"}) is None   # turned off meanwhile
    assert plan({"color_mode": "rgb", "color": {"r": 1, "g": 2, "b": 3}}, None) is None


# -- against a broker -------------------------------------------------------------------------------

@pytest.fixture
def broker():
    with FakeBroker(credentials=("mqtt_user", "pw")) as fake:
        yield fake


@pytest.fixture
def govee(broker):
    return FakeGovee(broker, {"AA01": DESK, "BB02": SHELF, "CC03": HALL}, segments=2)


@pytest.fixture
def make_lights(monkeypatch, make_builtin_app, broker, tmp_path):
    made = []

    def make(env=None, config_text=None, data_dir=None):
        for key in ("GOVEE_MQTT_HOST", "GOVEE_MQTT_PORT", "GOVEE_MQTT_USER", "GOVEE_MQTT_PASSWORD", "GOVEE_MQTT_DISCOVERY_PREFIX"):
            monkeypatch.delenv(key, raising=False)
        default = {"GOVEE_MQTT_HOST": "127.0.0.1", "GOVEE_MQTT_PORT": str(broker.port), "GOVEE_MQTT_USER": "mqtt_user", "GOVEE_MQTT_PASSWORD": "pw"}
        for key, value in (default if env is None else env).items():
            monkeypatch.setenv(key, value)
        text = config_text or "widgets:\n  - {id: lights, col: 1, row: 1, settings: {fade_seconds: 0}}\n"
        app = make_builtin_app(config_text=text, data_dir=data_dir or (tmp_path / "data"))
        module = sys.modules["foreground_widget_lights"]
        now = {"t": time.time()}   # the backend read the real clock while starting
        covers = Covers({RED_COVER: cover((200, 30, 30)), BLUE_COVER: cover((20, 40, 220))})
        sleeps = []
        module.clock = lambda: now["t"]
        module.sleep = sleeps.append
        module.spawn = lambda work: work()
        module.opener = covers
        made.append(module)
        rig = type("Rig", (), {})()
        rig.app, rig.client, rig.module, rig.now, rig.covers, rig.sleeps = app, app.test_client(), module, now, covers, sleeps
        rig.tick = module.tick_now
        rig.state = lambda: rig.client.get(f"{ROOT}/state").get_json()
        return rig

    yield make
    for module in made:
        module.shutdown_now()


def lights_listed(rig, count):
    """Wait until count lights have reported their state, ticking as the timer would."""
    def ready():
        listed = rig.state()["lights"]
        if len([l for l in listed if l["available"]]) >= count:
            return listed
        rig.now["t"] += 10   # lights announced before their state topics were heard are asked for again
        rig.tick()
        return None
    return wait_for(ready)


def play(rig, art=RED_COVER, title="So What"):
    rig.client.post("/api/events/now-playing", json={"event": "track", "data": {"title": title, "artist": "Miles Davis", "art_url": art}}, headers=AUTH)


def commands(govee, lid):
    return [command for light, command in govee.commands if light == lid]


def test_lights_are_found_through_discovery_with_their_rooms(make_lights, broker, govee):
    rig = make_lights()
    listed = lights_listed(rig, 3)
    assert [(l["id"], l["name"], l["area"], l["on"]) for l in listed] == [
        ("gv2mqtt-AA01", "Desk Lamp", "Office", True),
        ("gv2mqtt-CC03", "Hall Strip", None, False),
        ("gv2mqtt-BB02", "Shelf Bar", None, True),
    ]   # segments are left out
    assert "online" in broker.sent("homeassistant/status")   # asked govee2mqtt to announce, as Home Assistant does
    state = rig.state()
    assert state["broker"] == {"configured": True, "connected": True, "error": None}
    assert state["enabled"] is True and state["playing"] is False and state["color"] is None


def test_a_chosen_light_takes_the_covers_colour_and_keeps_its_brightness(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01", "gv2mqtt-CC03"]})
    play(rig)
    sent = wait_for(lambda: commands(govee, "AA01"))
    assert sent[-1]["state"] == "ON" and sent[-1]["color"]["r"] == 255 and sent[-1]["color"]["g"] < 60
    assert all("brightness" not in c for _, c in govee.commands)
    assert commands(govee, "BB02") == []      # not chosen
    assert commands(govee, "CC03") == []      # chosen, but off: left alone
    state = rig.state()
    assert state["playing"] and state["source"] == "now-playing" and state["source_name"] == "Now Playing"
    assert state["color"].startswith("#ff") and state["how"] == "dominant" and state["synced"] == 1
    assert state["track"] == {"title": "So What", "artist": "Miles Davis"}


def test_colour_fades_in_steps(make_lights, govee):
    rig = make_lights(config_text="widgets:\n  - {id: lights, col: 1, row: 1, settings: {fade_seconds: 1}}\n")
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    play(rig)
    sent = wait_for(lambda: len(commands(govee, "AA01")) >= 4 and commands(govee, "AA01"))
    reds = [c["color"]["r"] for c in sent]
    assert len(sent) == 4 and reds == sorted(reds) and reds[0] > 10 and reds[-1] == 255
    assert rig.sleeps == [0.25, 0.25, 0.25]


def test_one_change_per_cover_not_per_tick_or_track(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    play(rig)
    wait_for(lambda: commands(govee, "AA01"))
    rig.tick()
    play(rig, title="Freddie Freeloader")          # same album, same cover
    rig.tick()
    assert len(commands(govee, "AA01")) == 1
    assert rig.covers.asked == [RED_COVER]          # the cover is read once
    play(rig, art=BLUE_COVER, title="Other")
    wait_for(lambda: len(commands(govee, "AA01")) == 2)
    assert commands(govee, "AA01")[-1]["color"]["b"] == 255


def test_when_the_music_stops_lights_go_back_to_how_they_were(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01", "gv2mqtt-BB02"]})
    play(rig)
    wait_for(lambda: commands(govee, "AA01") and commands(govee, "BB02"))
    rig.now["t"] += 100                       # past 90 seconds of quiet: nothing is playing
    rig.tick()
    assert rig.state()["playing"] is False and len(commands(govee, "AA01")) == 1   # not before idle_seconds
    rig.now["t"] += 60
    rig.tick()
    wait_for(lambda: len(commands(govee, "BB02")) == 2 and len(commands(govee, "AA01")) == 2)
    assert commands(govee, "AA01")[-1] == {"state": "ON", "color": {"r": 10, "g": 200, "b": 30}}
    assert commands(govee, "BB02")[-1] == {"state": "ON", "color_temp": 370}
    wait_for(lambda: govee.lights["BB02"]["state"]["color_mode"] == "color_temp")
    state = rig.state()
    assert state["synced"] == 0 and state["color"] is None


def test_a_light_turned_off_meanwhile_stays_off(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    play(rig)
    wait_for(lambda: commands(govee, "AA01"))
    govee.set("AA01", state="OFF")
    wait_for(lambda: not [l for l in rig.state()["lights"] if l["id"] == "gv2mqtt-AA01"][0]["on"])
    rig.now["t"] += 200
    rig.tick()
    assert len(commands(govee, "AA01")) == 1


def test_switching_sync_off_puts_lights_back_at_once_and_on_again_recolours(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    play(rig)
    wait_for(lambda: commands(govee, "AA01"))
    assert rig.client.post(f"{ROOT}/choose", json={"enabled": False}).get_json()["enabled"] is False
    wait_for(lambda: len(commands(govee, "AA01")) == 2)
    assert commands(govee, "AA01")[-1]["color"] == {"r": 10, "g": 200, "b": 30}
    wait_for(lambda: govee.lights["AA01"]["state"]["color"]["g"] == 200 and rig.state()["lights"][0]["on"])
    rig.client.post(f"{ROOT}/choose", json={"enabled": True})
    wait_for(lambda: len(commands(govee, "AA01")) == 3)
    assert commands(govee, "AA01")[-1]["color"]["r"] == 255


def test_unticking_a_light_puts_it_back(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01", "gv2mqtt-BB02"]})
    play(rig)
    wait_for(lambda: commands(govee, "AA01") and commands(govee, "BB02"))
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    wait_for(lambda: len(commands(govee, "BB02")) == 2)
    assert commands(govee, "BB02")[-1] == {"state": "ON", "color_temp": 370}
    assert len(commands(govee, "AA01")) == 1


def test_a_cover_that_cannot_be_read_changes_nothing(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    play(rig, art="https://covers.example/missing.png")
    rig.tick()
    assert govee.commands == [] and rig.state()["playing"] is True and rig.state()["color"] is None
    rig.tick()
    assert rig.covers.asked == ["https://covers.example/missing.png"]   # not asked again every tick


def test_follows_spotify_and_the_source_that_started_last_wins(make_lights, govee, monkeypatch):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    original = WidgetContext.read
    spotify = {"playing": True, "track": {"title": "Pelota", "artist": "Khruangbin", "image": BLUE_COVER, "paused": False}}

    def read(self, widget_id, path, instance_id=None):
        if widget_id == "spotify":
            return spotify
        return original(self, widget_id, path, instance_id)

    monkeypatch.setattr(WidgetContext, "read", read)
    rig.tick()
    wait_for(lambda: commands(govee, "AA01"))
    assert commands(govee, "AA01")[-1]["color"]["b"] == 255 and rig.state()["source"] == "spotify"
    rig.now["t"] += 5
    play(rig)                                    # the record player starts later: it wins
    wait_for(lambda: len(commands(govee, "AA01")) == 2)
    assert commands(govee, "AA01")[-1]["color"]["r"] == 255 and rig.state()["source"] == "now-playing"
    spotify["track"] = dict(spotify["track"], paused=True)
    rig.now["t"] += 200                          # the record ends and Spotify is paused
    rig.tick()
    wait_for(lambda: len(commands(govee, "AA01")) == 3)
    assert commands(govee, "AA01")[-1]["color"] == {"r": 10, "g": 200, "b": 30}


def test_sources_can_be_limited(make_lights, govee, monkeypatch):
    rig = make_lights(config_text="widgets:\n  - {id: lights, col: 1, row: 1, settings: {fade_seconds: 0, sources: [now-playing]}}\n")
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-AA01"]})
    original = WidgetContext.read
    monkeypatch.setattr(WidgetContext, "read", lambda self, w, p, instance_id=None: (
        {"playing": True, "track": {"title": "x", "artist": "y", "image": BLUE_COVER}} if w == "spotify" else original(self, w, p, instance_id)))
    rig.tick()
    assert govee.commands == [] and rig.state()["playing"] is False


def test_choices_and_the_list_of_lights_survive_a_restart(make_lights, govee, broker, tmp_path):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.client.post(f"{ROOT}/choose", json={"lights": ["gv2mqtt-BB02"], "enabled": False})
    rig.module.shutdown_now()
    again = make_lights(env={})                  # no broker this time: the remembered list still shows
    state = again.state()
    assert state["broker"]["configured"] is False and state["enabled"] is False
    assert [(l["name"], l["chosen"], l["available"]) for l in state["lights"]] == [
        ("Desk Lamp", False, False), ("Hall Strip", False, False), ("Shelf Bar", True, False)]


def test_without_a_broker_nothing_breaks(make_lights):
    rig = make_lights(env={})
    play(rig)
    rig.tick()
    state = rig.state()
    assert state["broker"] == {"configured": False, "connected": False, "error": None}
    assert state["lights"] == [] and state["playing"] is False


def test_a_refused_login_is_reported(make_lights, broker):
    rig = make_lights(env={"GOVEE_MQTT_HOST": "127.0.0.1", "GOVEE_MQTT_PORT": str(broker.port), "GOVEE_MQTT_USER": "mqtt_user", "GOVEE_MQTT_PASSWORD": "wrong"})
    error = wait_for(lambda: rig.state()["broker"]["error"])
    assert "refused" in error.lower() and rig.state()["broker"]["connected"] is False


def test_the_password_never_reaches_a_page(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    for path in ("/state",):
        assert "pw" not in rig.client.get(f"{ROOT}{path}").get_data(as_text=True).replace("gv2mqtt", "")
    assert "pw" not in rig.client.get("/api/settings").get_data(as_text=True)


def test_find_asks_for_announcements_again(make_lights, broker, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    before = broker.sent("homeassistant/status").count("online")
    assert rig.client.post(f"{ROOT}/find").get_json() == {"asked": True}
    wait_for(lambda: broker.sent("homeassistant/status").count("online") == before + 1)


def test_reconnects_after_the_broker_drops_it(make_lights, broker, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    connects = len(broker.connects)
    broker.kick_clients()
    wait_for(lambda: len(broker.connects) > connects, timeout=10)
    wait_for(lambda: rig.state()["broker"]["connected"])
    assert broker.subscribed("gv2mqtt/light/AA01/state")


@pytest.mark.parametrize("body", [[], {"enabled": "yes"}, {"lights": "gv2mqtt-AA01"}, {"lights": [1]}, {"lights": ["x"] * 101}, {"lights": [""]}])
def test_choose_refuses_nonsense(make_lights, body):
    rig = make_lights(env={})
    assert rig.client.post(f"{ROOT}/choose", json=body).status_code == 400


def test_pages_are_told_when_something_changes(make_lights, govee):
    rig = make_lights()
    subscription = rig.app.extensions["foreground"].bus.subscribe()
    lights_listed(rig, 3)
    rig.tick()
    told = []
    while (message := subscription.get(0.05)) is not None:
        told.append((message.topic, message.event))
    assert ("lights", "changed") in told
    rig.tick()
    assert subscription.get(0.05) is None        # nothing new: nothing said


# -- the broker, entered on the panel -----------------------------------------------------------------

def save_broker(rig, **body):
    return rig.client.post(f"{ROOT}/broker", json=body)


def test_the_broker_is_entered_on_the_panel_and_its_password_never_comes_back(make_lights, broker, govee, tmp_path):
    rig = make_lights(env={})
    assert rig.client.get(f"{ROOT}/broker").get_json() == {"host": "", "port": 1883, "user": "", "password_set": False, "prefix": "homeassistant", "from": None}
    answer = save_broker(rig, host="127.0.0.1", port=str(broker.port), user="mqtt_user", password="pw")
    assert answer.status_code == 200
    body = answer.get_json()
    assert {k: body[k] for k in ("host", "port", "user", "password_set", "from")} == {"host": "127.0.0.1", "port": broker.port, "user": "mqtt_user", "password_set": True, "from": "panel"}
    assert "pw" not in answer.get_data(as_text=True).replace("gv2mqtt", "")
    lights_listed(rig, 3)
    assert "pw" not in rig.client.get(f"{ROOT}/broker").get_data(as_text=True)
    stored = tmp_path / "data" / "lights" / "broker.json"
    assert stored.stat().st_mode & 0o077 == 0     # only the server's own user can read it


def test_the_panels_broker_wins_over_the_environment_and_an_empty_host_switches_it_off(make_lights, broker, govee):
    rig = make_lights(env={"GOVEE_MQTT_HOST": "127.0.0.1", "GOVEE_MQTT_PORT": "1", "GOVEE_MQTT_USER": "x", "GOVEE_MQTT_PASSWORD": "y"})
    assert rig.client.get(f"{ROOT}/broker").get_json()["from"] == "environment"
    save_broker(rig, host="127.0.0.1", port=broker.port, user="mqtt_user", password="pw")
    lights_listed(rig, 3)
    save_broker(rig, host="")
    state = rig.state()
    assert state["broker"] == {"configured": False, "connected": False, "error": None}
    assert rig.client.get(f"{ROOT}/broker").get_json()["from"] is None


def test_an_empty_password_keeps_the_stored_one_only_for_the_same_host(make_lights, broker, govee):
    rig = make_lights(env={})
    save_broker(rig, host="127.0.0.1", port=broker.port, user="mqtt_user", password="pw")
    lights_listed(rig, 3)
    save_broker(rig, host="127.0.0.1", port=broker.port, user="mqtt_user", password="")   # e.g. the user changed only the port
    assert rig.client.get(f"{ROOT}/broker").get_json()["password_set"] is True
    save_broker(rig, host="localhost", port=broker.port, user="mqtt_user", password="")
    assert rig.client.get(f"{ROOT}/broker").get_json()["password_set"] is False   # a new host is not sent the old password


def test_changing_the_broker_reconnects_at_once(make_lights, broker, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    with FakeBroker() as other:
        FakeGovee(other, {"ZZ09": {"name": "Porch", "state": {"state": "ON", "color_mode": "rgb", "color": {"r": 1, "g": 2, "b": 3}}}})
        save_broker(rig, host="127.0.0.1", port=other.port)
        wait_for(lambda: other.connects)
        wait_for(lambda: any(l["name"] == "Porch" for l in lights_listed(rig, 1)))
        assert rig.state()["broker"]["connected"] is True


def test_test_connection(make_lights, broker):
    rig = make_lights(env={})
    test = lambda **body: rig.client.post(f"{ROOT}/broker/test", json=body)
    good = test(host="127.0.0.1", port=broker.port, user="mqtt_user", password="pw")
    assert good.get_json() == {"ok": True, "message": f"Connected to 127.0.0.1:{broker.port}"}
    refused = test(host="127.0.0.1", port=broker.port, user="mqtt_user", password="wrong").get_json()
    assert refused["ok"] is False and "refused" in refused["message"]
    with socket.socket() as spare:
        spare.bind(("127.0.0.1", 0))
        closed = spare.getsockname()[1]
    unreachable = test(host="127.0.0.1", port=closed).get_json()
    assert unreachable["ok"] is False and "Could not reach" in unreachable["message"]
    assert test(host="").status_code == 400
    assert rig.client.get(f"{ROOT}/broker").get_json()["host"] == ""        # a test saves nothing


def test_test_connection_uses_the_stored_password_for_the_same_host(make_lights, broker):
    rig = make_lights(env={})
    save_broker(rig, host="127.0.0.1", port=broker.port, user="mqtt_user", password="pw")
    answer = rig.client.post(f"{ROOT}/broker/test", json={"host": "127.0.0.1", "port": broker.port, "user": "mqtt_user", "password": ""})
    assert answer.get_json()["ok"] is True


@pytest.mark.parametrize("body", [[], {"host": 5}, {"host": "a b"}, {"host": "http://x"}, {"host": "x", "port": 0}, {"host": "x", "port": "99999"},
                                  {"host": "x", "port": True}, {"host": "x", "prefix": "home/#"}, {"host": "x", "password": 7}])
def test_saving_a_broker_refuses_nonsense(make_lights, body):
    rig = make_lights(env={})
    assert rig.client.post(f"{ROOT}/broker", json=body).status_code == 400
