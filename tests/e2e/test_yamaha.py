"""The Yamaha receiver's panel on the control page, against stand-ins for both of Yamaha's APIs."""
import sys
from pathlib import Path

import pytest
from playwright.sync_api import expect

from foreground import yamaha

sys.path.insert(0, str(Path(__file__).parent.parent))   # the e2e folder is not a package
from yamaha_fake import MusicCast, Ync  # noqa: E402

RECEIVER = """
connections:
  yamaha: {url: '192.168.1.20'}
widgets:
  - {id: good-backend, col: 1, row: 1}
"""
PANEL = '.fg-device[data-device="yamaha"]'


@pytest.fixture
def ync(monkeypatch):
    yamaha.forget()
    fake = Ync()
    monkeypatch.setattr(yamaha, "opener", fake)
    yield fake
    yamaha.forget()


@pytest.fixture
def musiccast(monkeypatch):
    yamaha.forget()
    fake = MusicCast()
    monkeypatch.setattr(yamaha, "opener", fake)
    yield fake
    yamaha.forget()


def test_no_panel_until_a_receiver_is_set_up(page, make_live):
    live = make_live()
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(live.url + "/control")
    expect(page.locator(".fg-control-row").first).to_be_visible()
    expect(page.locator(".fg-control-devices")).to_be_hidden()
    assert page.locator(".fg-control").bounding_box()["width"] <= 560


def test_the_panel_sits_beside_the_list_on_a_wide_screen_and_under_it_on_a_phone(page, make_live, ync):
    live = make_live(RECEIVER)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(live.url + "/control")
    expect(page.locator(PANEL + " .yam-model")).to_have_text("RX-V475")
    main, panel = page.locator(".fg-control").bounding_box(), page.locator(PANEL).bounding_box()
    assert panel["x"] >= main["x"] + main["width"] - 1 and abs(panel["y"] - main["y"]) < 40
    page.set_viewport_size({"width": 400, "height": 800})
    main, panel = page.locator(".fg-control").bounding_box(), page.locator(PANEL).bounding_box()
    assert panel["y"] >= main["y"] + main["height"] - 1
    assert page.evaluate("document.documentElement.scrollWidth") <= 400


def test_the_controls_drive_an_older_rxv(page, make_live, ync):
    live = make_live(RECEIVER)
    page.goto(live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-yam", "on")
    expect(panel.locator(".yam-volume-text")).to_have_text("-40.0 dB")
    expect(panel.locator(".yam-input")).to_have_value("HDMI1")
    expect(panel.locator(".yam-input option").first).to_have_text("Apple TV")

    panel.locator(".yam-mute").click()
    expect(panel.locator(".yam-mute")).to_have_attribute("aria-pressed", "true")
    assert ync.s["mute"] == "On"

    panel.locator(".yam-up").click()
    expect(panel.locator(".yam-volume-text")).to_have_text("-39.0 dB")

    panel.locator(".yam-input").select_option("AV1")
    expect(panel.locator(".yam-input")).to_have_value("AV1")
    assert ync.s["input"] == "AV1"

    panel.locator(".yam-program").select_option("Straight")
    expect(panel.locator(".yam-program")).to_have_value("Straight")
    assert ync.s["straight"] == "On"

    panel.locator(".yam-tone-summary").click()
    expect(panel.locator(".yam-treble-text")).to_have_text("-1.5 dB")
    panel.locator(".yam-bass").fill("20")
    expect(panel.locator(".yam-bass-text")).to_have_text("+2.0 dB")
    assert ync.s["bass"] == 20

    panel.locator(".yam-power").click()
    expect(panel).to_have_attribute("data-yam", "standby")
    expect(panel.locator(".yam-input")).to_be_disabled()
    expect(panel.locator(".yam-power")).to_be_enabled()
    assert ync.s["power"] == "Standby"


def test_a_musiccast_receiver_without_tone_hides_it(page, make_live, monkeypatch):
    yamaha.forget()
    monkeypatch.setattr(yamaha, "opener", MusicCast(tone=False))
    live = make_live(RECEIVER)
    page.goto(live.url + "/control")
    expect(page.locator(PANEL + " .yam-model")).to_have_text("RX-V685")
    expect(page.locator(PANEL + " .yam-tone")).to_be_hidden()
    expect(page.locator(PANEL + " .yam-input option").first).to_have_text("Apple TV")
    yamaha.forget()


def test_a_receiver_that_stops_answering_says_so_and_comes_back(page, make_live, musiccast):
    live = make_live(RECEIVER)
    page.goto(live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-yam", "on")
    musiccast.down = True
    expect(panel).to_have_attribute("data-yam", "offline", timeout=8000)
    expect(panel.locator(".fg-device-note")).to_contain_text("Could not reach")
    expect(panel.locator(".yam-mute")).to_be_disabled()
    musiccast.down = False
    expect(panel).to_have_attribute("data-yam", "on", timeout=8000)


def test_the_settings_page_test_names_the_model(page, make_live, ync):
    live = make_live(RECEIVER)
    page.goto(live.url + "/settings")
    page.locator('.fg-settings-item[data-connection="yamaha"]').click()
    page.locator(".fg-btn--test").click()
    expect(page.locator(".fg-settings-test")).to_have_text("RX-V475 (YNC) answered.")
