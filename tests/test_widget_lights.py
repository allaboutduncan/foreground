"""The Lights widget: colours MQTT lights (govee2mqtt) from the cover of what is playing, and puts them back."""
import io
import json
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
    govee.lights = {"AB12": {"name": "Desk Lamp", "state": {}, "room": "Office", "effects": ["Sunrise"]}}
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


def lights_config(connection, settings):
    """foreground.yaml with the mqtt connection (when given) and one Lights placement. JSON is YAML."""
    text = f"connections:\n  mqtt: {json.dumps(connection)}\n" if connection else ""
    return text + "widgets:\n  - " + json.dumps({"id": "lights", "col": 1, "row": 1, "settings": settings}) + "\n"


@pytest.fixture
def make_lights(monkeypatch, make_builtin_app, broker, tmp_path):
    made = []

    def make(connection="default", env=None, data_dir=None, **settings):
        for key in ("GOVEE_MQTT_HOST", "GOVEE_MQTT_PORT", "GOVEE_MQTT_USER", "GOVEE_MQTT_PASSWORD", "GOVEE_MQTT_DISCOVERY_PREFIX"):
            monkeypatch.delenv(key, raising=False)
        for key, value in (env or {}).items():
            monkeypatch.setenv(key, value)
        if connection == "default":
            connection = {"url": f"127.0.0.1:{broker.port}", "user": "mqtt_user", "password": "pw"}
        settings = {"fade_seconds": 0, **settings}
        app = make_builtin_app(config_text=lights_config(connection, settings), data_dir=data_dir or (tmp_path / "data"))
        module = sys.modules["foreground_widget_lights"]
        now = {"t": time.time()}   # the backend read the real clock while starting
        covers = Covers({RED_COVER: cover((200, 30, 30)), BLUE_COVER: cover((20, 40, 220))})
        sleeps = []
        module.clock = lambda: now["t"]
        module.sleep = sleeps.append
        module.spawn = lambda work: work()
        module.opener = covers
        module.LIST_WAIT_SECONDS = 0.4
        made.append(module)
        rig = type("Rig", (), {})()
        rig.app, rig.client, rig.module, rig.now, rig.covers, rig.sleeps = app, app.test_client(), module, now, covers, sleeps
        registry = app.extensions["foreground"].registry
        current = {"connection": connection, "settings": settings}

        def configure(connection="same", **changes):
            """Save new settings as the settings page does (rewrite foreground.yaml, reload), then tick."""
            if connection != "same":
                current["connection"] = connection
            current["settings"] = {**current["settings"], **changes}
            registry.config_path.write_text(lights_config(current["connection"], current["settings"]))
            registry.reload_config()
            module.tick_now()

        rig.configure = configure
        rig.tick = module.tick_now
        rig.state = lambda: rig.client.get(f"{ROOT}/state").get_json()
        rig.offered = lambda: rig.client.get(f"{ROOT}/lights").get_json()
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
    rig.configure(lights=["gv2mqtt-AA01", "gv2mqtt-CC03"])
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
    rig = make_lights(fade_seconds=1)
    lights_listed(rig, 3)
    rig.configure(lights=["gv2mqtt-AA01"])
    play(rig)
    sent = wait_for(lambda: len(commands(govee, "AA01")) >= 4 and commands(govee, "AA01"))
    reds = [c["color"]["r"] for c in sent]
    assert len(sent) == 4 and reds == sorted(reds) and reds[0] > 10 and reds[-1] == 255
    assert rig.sleeps == [0.25, 0.25, 0.25]


def test_one_change_per_cover_not_per_tick_or_track(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.configure(lights=["gv2mqtt-AA01"])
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
    rig.configure(lights=["gv2mqtt-AA01", "gv2mqtt-BB02"])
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
    rig.configure(lights=["gv2mqtt-AA01"])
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
    rig.configure(lights=["gv2mqtt-AA01"])
    play(rig)
    wait_for(lambda: commands(govee, "AA01"))
    rig.configure(sync=False)
    assert rig.state()["enabled"] is False
    wait_for(lambda: len(commands(govee, "AA01")) == 2)
    assert commands(govee, "AA01")[-1]["color"] == {"r": 10, "g": 200, "b": 30}
    wait_for(lambda: govee.lights["AA01"]["state"]["color"]["g"] == 200 and rig.state()["lights"][0]["on"])
    rig.configure(sync=True)
    wait_for(lambda: len(commands(govee, "AA01")) == 3)
    assert commands(govee, "AA01")[-1]["color"]["r"] == 255


def test_unticking_a_light_puts_it_back(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.configure(lights=["gv2mqtt-AA01", "gv2mqtt-BB02"])
    play(rig)
    wait_for(lambda: commands(govee, "AA01") and commands(govee, "BB02"))
    rig.configure(lights=["gv2mqtt-AA01"])
    wait_for(lambda: len(commands(govee, "BB02")) == 2)
    assert commands(govee, "BB02")[-1] == {"state": "ON", "color_temp": 370}
    assert len(commands(govee, "AA01")) == 1


def test_a_cover_that_cannot_be_read_changes_nothing(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.configure(lights=["gv2mqtt-AA01"])
    play(rig, art="https://covers.example/missing.png")
    rig.tick()
    assert govee.commands == [] and rig.state()["playing"] is True and rig.state()["color"] is None
    rig.tick()
    assert rig.covers.asked == ["https://covers.example/missing.png"]   # not asked again every tick


def test_follows_spotify_and_the_source_that_started_last_wins(make_lights, govee, monkeypatch):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.configure(lights=["gv2mqtt-AA01"])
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
    rig = make_lights(sources=["now-playing"])
    lights_listed(rig, 3)
    rig.configure(lights=["gv2mqtt-AA01"])
    original = WidgetContext.read
    monkeypatch.setattr(WidgetContext, "read", lambda self, w, p, instance_id=None: (
        {"playing": True, "track": {"title": "x", "artist": "y", "image": BLUE_COVER}} if w == "spotify" else original(self, w, p, instance_id)))
    rig.tick()
    assert govee.commands == [] and rig.state()["playing"] is False


def test_the_list_of_lights_survives_a_restart(make_lights, govee, broker, tmp_path):
    rig = make_lights(lights=["gv2mqtt-BB02"], sync=False)
    lights_listed(rig, 3)
    rig.module.shutdown_now()
    again = make_lights(connection=None, lights=["gv2mqtt-BB02"], sync=False)   # no broker this time: the remembered list still shows
    state = again.state()
    assert state["broker"]["configured"] is False and state["enabled"] is False
    assert [(l["name"], l["chosen"], l["available"]) for l in state["lights"]] == [
        ("Desk Lamp", False, False), ("Hall Strip", False, False), ("Shelf Bar", True, False)]


def test_without_a_broker_nothing_breaks(make_lights):
    rig = make_lights(connection=None)
    play(rig)
    rig.tick()
    state = rig.state()
    assert state["broker"] == {"configured": False, "connected": False, "error": None}
    assert state["lights"] == [] and state["playing"] is False


def test_a_refused_login_is_reported(make_lights, broker):
    rig = make_lights(connection={"url": f"127.0.0.1:{broker.port}", "user": "mqtt_user", "password": "wrong"})
    error = wait_for(lambda: rig.state()["broker"]["error"])
    assert "refused" in error.lower() and rig.state()["broker"]["connected"] is False


def test_the_password_never_reaches_a_page(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    for path in ("/state", "/lights"):
        assert "pw" not in rig.client.get(f"{ROOT}{path}").get_data(as_text=True).replace("gv2mqtt", "")
    assert '"pw"' not in rig.client.get("/api/settings").get_data(as_text=True)


def test_the_environment_is_used_when_the_settings_page_has_no_broker(make_lights, broker, govee):
    rig = make_lights(connection=None, env={"GOVEE_MQTT_HOST": "127.0.0.1", "GOVEE_MQTT_PORT": str(broker.port),
                                            "GOVEE_MQTT_USER": "mqtt_user", "GOVEE_MQTT_PASSWORD": "pw"})
    lights_listed(rig, 3)
    assert rig.state()["broker"]["connected"] is True


def test_the_settings_pages_broker_wins_over_the_environment(make_lights, broker, govee):
    rig = make_lights(env={"GOVEE_MQTT_HOST": "127.0.0.1", "GOVEE_MQTT_PORT": "1", "GOVEE_MQTT_USER": "x", "GOVEE_MQTT_PASSWORD": "y"})
    lights_listed(rig, 3)
    assert rig.state()["broker"] == {"configured": True, "connected": True, "error": None}


def test_the_picker_is_offered_the_lights_found(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    govee.set("CC03", state="OFF")
    assert rig.offered() == {"ok": True, "error": None, "pending": False, "entities": [
        {"id": "gv2mqtt-AA01", "name": "Desk Lamp", "detail": "Office · on"},
        {"id": "gv2mqtt-CC03", "name": "Hall Strip", "detail": "off"},
        {"id": "gv2mqtt-BB02", "name": "Shelf Bar", "detail": "on"},
    ]}


def test_the_picker_says_what_is_missing(make_lights, broker):
    offered = make_lights(connection=None).offered()
    assert offered["ok"] is False and offered["entities"] == [] and "MQTT broker" in offered["error"]


def test_an_empty_list_asks_for_announcements_again_but_not_too_often(make_lights, broker):
    # govee2mqtt waits 15 seconds after "online" before it announces (HASS_REGISTER_DELAY in src/service/hass.rs),
    # so a list asked for just after saving the broker is empty: the settings page is told to ask again.
    rig = make_lights()                          # no govee2mqtt on this broker: nothing is announced
    wait_for(lambda: rig.state()["broker"]["connected"])
    before = broker.sent("homeassistant/status").count("online")
    assert rig.offered() == {"ok": True, "entities": [], "error": None, "pending": True}
    assert broker.sent("homeassistant/status").count("online") == before    # asked on connecting a moment ago
    rig.now["t"] += 20
    assert rig.offered()["pending"] is True
    wait_for(lambda: broker.sent("homeassistant/status").count("online") == before + 1)
    rig.offered()
    assert broker.sent("homeassistant/status").count("online") == before + 1


def test_changing_the_broker_on_the_settings_page_reconnects(make_lights, broker, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    with FakeBroker() as other:
        FakeGovee(other, {"ZZ09": {"name": "Porch", "state": {"state": "ON", "color_mode": "rgb", "color": {"r": 1, "g": 2, "b": 3}}}})
        rig.configure(connection={"url": f"127.0.0.1:{other.port}"})
        wait_for(lambda: other.connects)
        wait_for(lambda: any(l["name"] == "Porch" for l in lights_listed(rig, 1)))
        assert rig.state()["broker"]["connected"] is True


def test_removing_the_broker_disconnects(make_lights, broker, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    rig.configure(connection=None)
    assert rig.state()["broker"] == {"configured": False, "connected": False, "error": None}


def test_the_lights_panel_is_gone_from_the_control_page(make_lights):
    rig = make_lights()
    assert rig.app.extensions["foreground"].registry.manifests["lights"].control is None
    for path in ("/choose", "/find", "/broker", "/broker/test"):
        assert rig.client.post(f"{ROOT}{path}", json={}).status_code in (404, 405)


def test_reconnects_after_the_broker_drops_it(make_lights, broker, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    connects = len(broker.connects)
    broker.kick_clients()
    wait_for(lambda: len(broker.connects) > connects, timeout=10)
    wait_for(lambda: rig.state()["broker"]["connected"])
    assert broker.subscribed("gv2mqtt/light/AA01/state")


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


# -- music mode: lights with a microphone (H618A and the like) follow the record themselves -------------

STRING = {"name": "String Lights", "state": {"state": "ON", "color_mode": "rgb", "color": {"r": 250, "g": 120, "b": 20}, "brightness": 60, "effect": None},
          "effects": ["", "Sunrise", "Music: Energic", "Music: Rhythm", "Music: Spectrum"]}
ENERGIC = {"state": "ON", "effect": "Music: Energic"}


@pytest.fixture
def music_govee(broker):
    return FakeGovee(broker, {"AA01": DESK, "DD04": STRING})


def spotify_playing(monkeypatch, image=BLUE_COVER):
    original = WidgetContext.read
    spotify = {"playing": True, "track": {"title": "Pelota", "artist": "Khruangbin", "image": image, "paused": False}}
    monkeypatch.setattr(WidgetContext, "read", lambda self, w, p, instance_id=None: spotify if w == "spotify" else original(self, w, p, instance_id))
    return spotify


def test_discovery_keeps_a_lights_music_modes(lights_module):
    govee = FakeGovee.__new__(FakeGovee)
    govee.lights = {"DD04": {"name": "String Lights", "state": {}, "room": None, "effects": STRING["effects"]}}
    found = lights_module.parse_config(json.dumps(FakeGovee.config(govee, "DD04")).encode())
    assert found["music"] == ["Energic", "Rhythm", "Spectrum"]
    govee.lights["DD04"]["effects"] = ["Sunrise"]
    assert lights_module.parse_config(json.dumps(FakeGovee.config(govee, "DD04")).encode())["music"] == []


def test_a_music_light_turns_on_its_music_mode_while_a_record_plays_and_goes_back_after(make_lights, music_govee):
    rig = make_lights()
    lights_listed(rig, 2)
    rig.configure(music_lights=["gv2mqtt-DD04"])
    play(rig)
    wait_for(lambda: commands(music_govee, "DD04"))
    assert commands(music_govee, "DD04") == [ENERGIC]       # one command: the light's microphone does the rest
    assert commands(music_govee, "AA01") == []
    state = rig.state()
    assert state["music"] == 1 and state["synced"] == 1
    assert [l["music"] for l in state["lights"] if l["id"] == "gv2mqtt-DD04"] == ["Energic"]
    rig.tick()
    play(rig, art=BLUE_COVER, title="Next side")
    rig.tick()
    assert commands(music_govee, "DD04") == [ENERGIC]       # not sent again per track or tick
    rig.now["t"] += 100
    rig.tick()
    assert len(commands(music_govee, "DD04")) == 1          # a quiet spell, such as turning the record over, keeps it
    rig.now["t"] += 60
    rig.tick()
    wait_for(lambda: len(commands(music_govee, "DD04")) == 2)
    assert commands(music_govee, "DD04")[-1] == {"state": "ON", "color": {"r": 250, "g": 120, "b": 20}}
    assert rig.state()["music"] == 0


def test_the_music_mode_can_be_chosen(make_lights, music_govee):
    rig = make_lights(music_mode="rhythm")
    lights_listed(rig, 2)
    rig.configure(music_lights=["gv2mqtt-DD04"])
    play(rig)
    wait_for(lambda: commands(music_govee, "DD04"))
    assert commands(music_govee, "DD04") == [{"state": "ON", "effect": "Music: Rhythm"}]


def test_a_music_mode_the_light_lacks_falls_back_to_one_it_has(make_lights, music_govee):
    rig = make_lights(music_mode="Disco")
    lights_listed(rig, 2)
    rig.configure(music_lights=["gv2mqtt-DD04"])
    play(rig)
    wait_for(lambda: commands(music_govee, "DD04"))
    assert commands(music_govee, "DD04") == [ENERGIC]


def test_music_mode_is_for_the_record_only_and_cover_colour_for_the_rest(make_lights, music_govee, monkeypatch):
    rig = make_lights()
    lights_listed(rig, 2)
    rig.configure(lights=["gv2mqtt-AA01", "gv2mqtt-DD04"], music_lights=["gv2mqtt-DD04"])
    spotify = spotify_playing(monkeypatch)
    rig.tick()
    wait_for(lambda: commands(music_govee, "DD04") and commands(music_govee, "AA01"))
    assert commands(music_govee, "DD04")[-1]["color"]["b"] == 255     # Spotify: the cover's colour, like any light
    rig.now["t"] += 5
    play(rig)                                                          # the record starts later and wins
    wait_for(lambda: commands(music_govee, "DD04")[-1] == ENERGIC)
    assert commands(music_govee, "AA01")[-1]["color"]["r"] == 255      # the other light takes the record's cover
    spotify["track"] = dict(spotify["track"], title="Another", image=RED_COVER)
    rig.now["t"] += 5
    rig.tick()                                                         # Spotify starts a new track: it wins again
    wait_for(lambda: "color" in commands(music_govee, "DD04")[-1])
    assert commands(music_govee, "DD04")[-1]["color"]["r"] == 255


def test_a_light_only_in_music_mode_is_left_alone_for_streaming(make_lights, music_govee, monkeypatch):
    rig = make_lights()
    lights_listed(rig, 2)
    rig.configure(music_lights=["gv2mqtt-DD04"])
    spotify_playing(monkeypatch)
    rig.tick()
    rig.tick()
    assert commands(music_govee, "DD04") == []
    rig.now["t"] += 5
    play(rig)
    wait_for(lambda: commands(music_govee, "DD04") == [ENERGIC])
    rig.now["t"] += 5
    spotify_playing(monkeypatch, image=RED_COVER)                      # a new Spotify track: the record no longer leads
    rig.tick()
    wait_for(lambda: len(commands(music_govee, "DD04")) == 2)
    assert commands(music_govee, "DD04")[-1] == {"state": "ON", "color": {"r": 250, "g": 120, "b": 20}}   # put back


def test_a_record_without_a_cover_still_starts_music_mode(make_lights, music_govee):
    rig = make_lights()
    lights_listed(rig, 2)
    rig.configure(music_lights=["gv2mqtt-DD04"])
    play(rig, art=None)
    wait_for(lambda: commands(music_govee, "DD04") == [ENERGIC])


def test_a_light_without_music_modes_is_not_put_in_music_mode(make_lights, music_govee):
    rig = make_lights()
    lights_listed(rig, 2)
    rig.configure(lights=["gv2mqtt-AA01"], music_lights=["gv2mqtt-AA01"])
    play(rig)
    wait_for(lambda: commands(music_govee, "AA01"))
    assert all("effect" not in c for c in commands(music_govee, "AA01"))   # it takes the cover's colour instead


def test_switching_sync_off_takes_lights_out_of_music_mode(make_lights, music_govee):
    rig = make_lights()
    lights_listed(rig, 2)
    rig.configure(music_lights=["gv2mqtt-DD04"])
    play(rig)
    wait_for(lambda: commands(music_govee, "DD04") == [ENERGIC])
    rig.configure(sync=False)
    wait_for(lambda: len(commands(music_govee, "DD04")) == 2)
    assert commands(music_govee, "DD04")[-1]["color"] == {"r": 250, "g": 120, "b": 20}


def test_the_music_picker_offers_only_lights_with_music_modes(make_lights, music_govee):
    rig = make_lights()
    lights_listed(rig, 2)
    assert rig.client.get(f"{ROOT}/music-lights").get_json() == {"ok": True, "error": None, "pending": False, "entities": [
        {"id": "gv2mqtt-DD04", "name": "String Lights", "detail": "on · Energic, Rhythm, Spectrum"},
    ]}


def test_the_music_picker_explains_when_no_light_has_music_modes(make_lights, govee):
    rig = make_lights()
    lights_listed(rig, 3)
    offered = rig.client.get(f"{ROOT}/music-lights").get_json()
    assert offered["ok"] is False and offered["entities"] == [] and "API key" in offered["error"]
