"""The Lights card, and its broker and lights on the settings page, against a fake MQTT broker and govee2mqtt."""
import http.server
import io
import sys
import threading
from pathlib import Path

import pytest
import requests
from PIL import Image
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

sys.path.insert(0, str(Path(__file__).parent.parent))   # the e2e folder is not a package
from mqtt_fake import FakeBroker, FakeGovee, wait_for  # noqa: E402


CONFIG = """
theme: __THEME__
widgets:
  - {id: lights, col: 1, row: 1, width: 2, settings: {fade_seconds: 0, lights: [gv2mqtt-A1]}}
  - {id: now-playing, col: 1, row: 2, width: 2}
"""
LIGHTS = {
    "A1": {"name": "Floor Lamp", "room": "Living Room", "state": {"state": "ON", "color_mode": "color_temp", "color_temp": 370, "brightness": 60}},
    "B2": {"name": "Hall Strip", "state": {"state": "OFF"}},
    "C3": {"name": "String Lights", "state": {"state": "ON", "color_mode": "rgb", "color": {"r": 250, "g": 120, "b": 20}, "brightness": 60},
           "effects": ["", "Music: Energic", "Music: Rhythm"]},
}


@pytest.fixture
def covers():
    picture = io.BytesIO()
    Image.new("RGB", (100, 100), (20, 60, 200)).save(picture, "PNG")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(picture.getvalue())

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/cover.png"
    server.shutdown()


@pytest.fixture
def rig(make_live, monkeypatch):
    broker = FakeBroker()
    govee = FakeGovee(broker, LIGHTS)
    monkeypatch.setenv("GOVEE_MQTT_HOST", "127.0.0.1")
    monkeypatch.setenv("GOVEE_MQTT_PORT", str(broker.port))

    def make(theme="dusk", config=None):
        live = make_live(config_text=(config or CONFIG).replace("__THEME__", theme), widget_dirs=[PACKAGE_DIR / "widgets"])
        state = lambda: requests.get(f"{live.url}/api/widgets/lights/state", timeout=5).json()
        wait_for(lambda: len([l for l in state()["lights"] if l["available"]]) == 3, timeout=30)
        live.state = state
        return live

    yield make, govee
    sys.modules["foreground_widget_lights"].shutdown_now()
    broker.close()


def card(page):
    return page.frame_locator('.fg-card[data-widget="lights"] iframe')


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_the_card_shows_the_colour_the_lights_take(page, rig, covers, theme):
    make, govee = rig
    live = make(theme)
    page.goto(live.url)
    expect(card(page).locator(".lt-word")).to_have_text("Waiting for music")
    expect(card(page).locator(".lt-count")).to_have_text("1 light chosen")
    live.post_event("now-playing", "track", {"title": "Blue Train", "artist": "John Coltrane", "art_url": covers})
    expect(card(page).locator(".lt-word")).to_have_text("In sync", timeout=10000)
    expect(card(page).locator("html")).to_have_attribute("data-lights", "synced")
    expect(card(page).locator(".lt-detail")).to_have_text("Blue Train · Now Playing")
    swatch = card(page).locator(".lt-swatch")
    hex_colour = live.state()["color"]
    want = "rgb(%d, %d, %d)" % tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    assert want.endswith(", 255)")                    # the cover's blue, at full strength
    expect(swatch).to_have_css("background-color", want)
    assert govee.lights["A1"]["state"]["color_mode"] == "rgb"


def test_the_card_shows_lights_in_music_mode(page, rig, covers):
    make, govee = rig
    live = make(config=CONFIG.replace("lights: [gv2mqtt-A1]}", "lights: [gv2mqtt-A1], music_lights: [gv2mqtt-C3]}"))
    page.goto(live.url)
    live.post_event("now-playing", "track", {"title": "Blue Train", "artist": "John Coltrane", "art_url": covers})
    expect(card(page).locator(".lt-word")).to_have_text("Music mode", timeout=10000)
    expect(card(page).locator("html")).to_have_attribute("data-lights", "synced")
    expect(card(page).locator(".lt-detail")).to_have_text("Blue Train · Now Playing")
    expect(card(page).locator(".lt-count")).to_have_text("1 light dancing, 1 light in colour")
    assert govee.lights["C3"]["state"]["effect"] == "Music: Energic"


def test_without_a_broker_the_card_says_so(page, make_live, monkeypatch):
    monkeypatch.delenv("GOVEE_MQTT_HOST", raising=False)
    live = make_live(config_text=CONFIG.replace("__THEME__", "dusk"), widget_dirs=[PACKAGE_DIR / "widgets"])
    page.goto(live.url)
    expect(card(page).locator(".lt-word")).to_have_text("Not set up")
    expect(card(page).locator("html")).to_have_attribute("data-lights", "unset")


SETTINGS_CONFIG = """
widgets:
  - {id: lights, col: 1, row: 1, width: 2, settings: {fade_seconds: 0}}
"""
BROKER_ITEM = '.fg-settings-item[data-connection="mqtt"]'
BROKER_CARD = '.fg-settings-card[data-connection="mqtt"]'
FIELD = ' [data-setting="%s"] input'


def test_the_broker_and_the_lights_are_set_on_the_settings_page(page, make_live, monkeypatch):
    monkeypatch.delenv("GOVEE_MQTT_HOST", raising=False)
    broker = FakeBroker(credentials=("mqtt_user", "s3cret"))
    FakeGovee(broker, LIGHTS, delay=6)          # like govee2mqtt, which announces 15 seconds after it is asked
    try:
        live = make_live(config_text=SETTINGS_CONFIG, widget_dirs=[PACKAGE_DIR / "widgets"])
        page.goto(f"{live.url}/control")
        expect(page.locator('.fg-control-panel[data-widget="lights"]')).to_have_count(0)   # the control page only shows and dismisses

        page.goto(f"{live.url}/settings")
        page.locator('.fg-settings-item[data-widget="lights"]').click()
        lights = page.locator('.fg-settings-card[data-widget="lights"]')
        expect(lights.locator(' [data-setting="lights"] .fg-settings-pick-note')).to_contain_text("Set up the MQTT broker")

        expect(page.locator(BROKER_ITEM + " .fg-settings-item-detail")).to_have_text("Not set up")
        page.locator(BROKER_ITEM).click()
        card = page.locator(BROKER_CARD)
        expect(card).to_be_visible()
        card.locator(FIELD % "url").fill(f"127.0.0.1:{broker.port}")
        card.locator(FIELD % "user").fill("mqtt_user")
        card.locator(FIELD % "password").fill("wrong")
        card.locator(".fg-btn--test").click()
        expect(card.locator(".fg-settings-test")).to_have_attribute("data-kind", "bad")
        expect(card.locator(".fg-settings-test")).to_contain_text("refused")
        card.locator(FIELD % "password").fill("s3cret")
        card.locator(".fg-btn--test").click()
        expect(card.locator(".fg-settings-test")).to_have_attribute("data-kind", "ok")
        page.locator(".fg-btn--save").click()
        expect(page.locator(".fg-settings-message")).to_have_attribute("data-kind", "ok")
        expect(page.locator(BROKER_ITEM + " .fg-settings-item-detail")).to_have_text("Set up")

        page.locator('.fg-settings-item[data-widget="lights"]').click()
        picker = lights.locator(' [data-setting="lights"] .fg-settings-pick')
        expect(picker.locator("summary")).to_have_text("None chosen", timeout=15000)
        picker.locator("summary").click()
        expect(picker).to_contain_text("Still looking")             # nothing announced yet: the page asks again
        expect(picker.locator(".fg-settings-pick-option")).to_have_count(3, timeout=20000)
        expect(picker).to_have_attribute("open", "")                # still open after the list filled in
        expect(picker.locator(".fg-settings-pick-option").first).to_contain_text("Living Room · on", timeout=30000)
        expect(picker.locator(".fg-settings-pick-option").nth(1)).to_contain_text("Hall Strip")
        picker.locator('input[value="gv2mqtt-A1"]').check()
        expect(picker.locator("summary")).to_have_text("Floor Lamp")
        music = lights.locator(' [data-setting="music_lights"] .fg-settings-pick')
        music.locator("summary").click()
        expect(music.locator(".fg-settings-pick-option")).to_have_count(1, timeout=20000)   # only the light with music modes
        expect(music.locator(".fg-settings-pick-option")).to_contain_text("Energic, Rhythm")
        music.locator('input[value="gv2mqtt-C3"]').check()
        lights.locator(' [data-setting="sync"] input').uncheck()
        page.locator(".fg-btn--save").click()
        expect(page.locator(".fg-settings-message")).to_have_attribute("data-kind", "ok")

        state = lambda: requests.get(f"{live.url}/api/widgets/lights/state", timeout=5).json()
        wait_for(lambda: "music_lights" in (live.config_dir / "foreground.yaml").read_text() and "gv2mqtt-C3" in (live.config_dir / "foreground.yaml").read_text())
        wait_for(lambda: state()["enabled"] is False and [l["id"] for l in state()["lights"] if l["chosen"]] == ["gv2mqtt-A1"])
        assert state()["broker"]["connected"] is True
        assert "s3cret" not in requests.get(f"{live.url}/api/settings", timeout=5).text
        page.reload()
        page.locator(BROKER_ITEM).click()
        expect(card.locator(FIELD % "password")).to_have_value("")
        page.locator('.fg-settings-item[data-widget="lights"]').click()
        expect(picker.locator("summary")).to_have_text("Floor Lamp", timeout=15000)
    finally:
        sys.modules["foreground_widget_lights"].shutdown_now()
        broker.close()
