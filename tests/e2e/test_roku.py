"""The Roku TV panel beside the widget column on the control page, against a stand-in TV."""
import http.server
import threading

import pytest
from playwright.sync_api import expect

from tests.test_device_roku import ACTIVE, APPS, DEVICE_INFO

PANEL = '.fg-device[data-device="roku"]'


class FakeTv:
    def __init__(self):
        self.power = "PowerOn"
        self.reachable = True
        self.posts = []
        tv = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = {
                    "/query/device-info": DEVICE_INFO.replace(b"PowerOn", tv.power.encode()),
                    "/query/apps": APPS,
                    "/query/active-app": ACTIVE,
                }.get(self.path)
                if body is None or not tv.reachable:
                    self.send_response(404 if tv.reachable else 503)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                tv.posts.append(self.path)
                if self.path == "/keypress/PowerOff":
                    tv.power = "DisplayOff"
                if self.path == "/keypress/PowerOn":
                    tv.power = "PowerOn"
                self.send_response(200)
                self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.address = f"127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def tv():
    fake = FakeTv()
    yield fake
    fake.server.shutdown()


@pytest.fixture
def roku_live(make_live, tv):
    return make_live(config_text=f"connections:\n  roku: {{url: '{tv.address}'}}\nwidgets:\n  - {{id: good-backend, col: 1, row: 1}}\n")


def test_the_panel_sits_beside_the_widget_column_on_a_wide_screen(page, roku_live):
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(roku_live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-roku", "on")
    expect(panel.locator(".roku-name")).to_have_text("Living Room TV")
    expect(panel.locator(".roku-source")).to_have_value("12")
    column, aside = page.locator(".fg-control").bounding_box(), page.locator(".fg-control-devices").bounding_box()
    assert aside["x"] >= column["x"] + column["width"] - 1 and abs(aside["y"] - column["y"]) < 2


def test_the_panel_goes_under_the_column_on_a_phone(page, roku_live):
    page.set_viewport_size({"width": 400, "height": 800})
    page.goto(roku_live.url + "/control")
    expect(page.locator(PANEL)).to_have_attribute("data-roku", "on")
    column, aside = page.locator(".fg-control").bounding_box(), page.locator(".fg-control-devices").bounding_box()
    assert aside["y"] >= column["y"] + column["height"] - 1
    assert page.evaluate("document.documentElement.scrollWidth") <= 400


def test_keys_volume_and_inputs_reach_the_tv(page, roku_live, tv):
    page.goto(roku_live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-roku", "on")
    panel.get_by_role("button", name="Volume up").click()
    panel.get_by_role("button", name="Mute").click()
    panel.get_by_role("button", name="OK").click()
    panel.locator(".roku-source").select_option("tvinput.hdmi2")
    page.wait_for_timeout(500)
    assert tv.posts == ["/keypress/VolumeUp", "/keypress/VolumeMute", "/keypress/Select", "/launch/tvinput.hdmi2"]


def test_power_off_leaves_only_power_to_press(page, roku_live, tv):
    page.goto(roku_live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-roku", "on")
    panel.locator(".roku-power").click()
    expect(panel).to_have_attribute("data-roku", "off")
    expect(panel.locator(".roku-power")).to_have_attribute("aria-pressed", "false")
    expect(panel.locator(".roku-power")).to_be_enabled()
    expect(panel.get_by_role("button", name="Home")).to_be_disabled()
    expect(panel.locator(".fg-device-note")).to_have_text("The TV is off.")
    panel.locator(".roku-power").click()
    expect(panel).to_have_attribute("data-roku", "on")
    assert tv.posts == ["/keypress/PowerOff", "/keypress/PowerOn"]


def test_an_unreachable_tv_says_so(page, roku_live, tv):
    tv.reachable = False
    page.goto(roku_live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-roku", "offline")
    expect(panel.locator(".fg-device-note")).to_have_attribute("data-kind", "bad")
    expect(panel.locator(".roku-power")).to_be_disabled()


def test_no_panel_without_a_tv(page, live):
    page.goto(live.url + "/control")
    expect(page.locator(".fg-control-row").first).to_be_visible()
    expect(page.locator(".fg-control-devices")).to_be_hidden()
