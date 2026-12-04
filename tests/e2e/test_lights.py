"""The Lights card and its panel on the control page, against a fake MQTT broker and govee2mqtt."""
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
  - {id: lights, col: 1, row: 1, width: 2, settings: {fade_seconds: 0}}
  - {id: now-playing, col: 1, row: 2, width: 2}
"""
LIGHTS = {
    "A1": {"name": "Floor Lamp", "room": "Living Room", "state": {"state": "ON", "color_mode": "color_temp", "color_temp": 370, "brightness": 60}},
    "B2": {"name": "Hall Strip", "state": {"state": "OFF"}},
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

    def make(theme="dusk"):
        live = make_live(config_text=CONFIG.replace("__THEME__", theme), widget_dirs=[PACKAGE_DIR / "widgets"])
        state = lambda: requests.get(f"{live.url}/api/widgets/lights/state", timeout=5).json()
        wait_for(lambda: len([l for l in state()["lights"] if l["available"]]) == 2, timeout=30)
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
    requests.post(f"{live.url}/api/widgets/lights/choose", json={"lights": ["gv2mqtt-A1"]}, timeout=5)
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


def test_the_panel_picks_lights_and_switches_sync(page, rig):
    make, govee = rig
    live = make()
    page.goto(f"{live.url}/control")
    panel = page.frame_locator('.fg-control-panel[data-widget="lights"]')
    lamp = panel.get_by_label("Floor Lamp")
    expect(lamp).not_to_be_checked()
    expect(panel.locator(".lt-panel-list")).to_contain_text("Hall Strip · off")
    lamp.check()
    wait_for(lambda: live.state()["lights"][0]["chosen"])
    panel.get_by_label("Match the lights to the cover").uncheck()
    wait_for(lambda: live.state()["enabled"] is False)
    assert [l["id"] for l in live.state()["lights"] if l["chosen"]] == ["gv2mqtt-A1"]


def test_without_a_broker_the_card_says_so(page, make_live, monkeypatch):
    monkeypatch.delenv("GOVEE_MQTT_HOST", raising=False)
    live = make_live(config_text=CONFIG.replace("__THEME__", "dusk"), widget_dirs=[PACKAGE_DIR / "widgets"])
    page.goto(live.url)
    expect(card(page).locator(".lt-word")).to_have_text("Not set up")
    expect(card(page).locator("html")).to_have_attribute("data-lights", "unset")


def test_the_broker_is_entered_tested_and_saved_on_the_panel(page, make_live, monkeypatch):
    monkeypatch.delenv("GOVEE_MQTT_HOST", raising=False)
    broker = FakeBroker(credentials=("mqtt_user", "s3cret"))
    FakeGovee(broker, LIGHTS)
    try:
        live = make_live(config_text=CONFIG.replace("__THEME__", "dusk"), widget_dirs=[PACKAGE_DIR / "widgets"])
        page.goto(f"{live.url}/control")
        panel = page.frame_locator('.fg-control-panel[data-widget="lights"]')
        expect(panel.locator(".lt-panel-note")).to_have_text("No MQTT broker is set up. Enter it below.")
        panel.get_by_label("Host").fill("127.0.0.1")
        panel.get_by_label("Port").fill(str(broker.port))
        panel.get_by_label("User").fill("mqtt_user")
        panel.get_by_label("Password").fill("wrong")
        panel.get_by_role("button", name="Test connection").click()
        expect(panel.locator(".lt-panel-broker-note")).to_contain_text("refused")
        expect(panel.locator(".lt-panel-broker-note")).to_have_attribute("data-kind", "bad")
        panel.get_by_label("Password").fill("s3cret")
        panel.get_by_role("button", name="Test connection").click()
        expect(panel.locator(".lt-panel-broker-note")).to_have_text(f"Connected to 127.0.0.1:{broker.port}")
        panel.get_by_role("button", name="Save").click()
        expect(panel.get_by_label("Floor Lamp")).to_be_visible(timeout=30000)
        expect(panel.get_by_label("Password")).to_have_value("")
        expect(panel.get_by_label("Password")).to_have_attribute("placeholder", "Saved")
        assert "s3cret" not in requests.get(f"{live.url}/api/widgets/lights/broker", timeout=5).text
        page.goto(live.url)
        expect(card(page).locator(".lt-word")).to_have_text("Waiting for music")
    finally:
        sys.modules["foreground_widget_lights"].shutdown_now()
        broker.close()
