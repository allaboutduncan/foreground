"""The Raspberry Pi panel on the control page and the Fan panel on the settings page, with a fake thermal zone and GPIO."""
import pytest
import yaml
from playwright.sync_api import expect

from foreground import pi
from tests.test_device_pi import FakeLine

PANEL = '.fg-device[data-device="pi"]'
FAN = "fan: {pin: 14, on_at: 65, off_at: 55}\nwidgets:\n  - {id: good-backend, col: 1, row: 1}\n"
NO_FAN = "widgets:\n  - {id: good-backend, col: 1, row: 1}\n"


@pytest.fixture
def board(tmp_path, monkeypatch):
    path = tmp_path / "temp"
    path.write_text("52300\n")
    log = []
    monkeypatch.setattr(pi, "thermal_path", path)
    monkeypatch.setattr(pi, "open_line", lambda pin, value: FakeLine(log, pin, value))
    return path


def test_the_panel_shows_the_temperature_and_the_fan(page, make_live, board):
    live = make_live(config_text=FAN)
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-pi", "ready")
    expect(panel.locator(".pi-temp")).to_have_text("52.3 °C")
    expect(panel).to_have_attribute("data-fan", "off")
    expect(panel.locator(".pi-fan-state")).to_have_text("Stopped")
    expect(panel.locator('.pi-mode[data-mode="auto"]')).to_have_attribute("aria-pressed", "true")
    expect(panel.locator(".fg-device-note")).to_have_text("Auto: on at 65 °C, off at 55 °C.")
    column, aside = page.locator(".fg-control").bounding_box(), page.locator(".fg-control-devices").bounding_box()
    assert aside["x"] >= column["x"] + column["width"] - 1


def test_on_by_hand_runs_the_fan(page, make_live, board):
    live = make_live(config_text=FAN)
    page.goto(live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-fan", "off")
    panel.get_by_role("button", name="On", exact=True).click()
    expect(panel).to_have_attribute("data-fan", "on")
    expect(panel.locator('.pi-mode[data-mode="on"]')).to_have_attribute("aria-pressed", "true")
    assert live.app.extensions["foreground"].fan.snapshot()["running"] is True


def test_a_rising_temperature_turns_the_fan_on(page, make_live, board):
    live = make_live(config_text=FAN)
    page.goto(live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel).to_have_attribute("data-fan", "off")
    board.write_text("67000\n")
    expect(panel).to_have_attribute("data-fan", "on", timeout=8000)
    expect(panel).to_have_attribute("data-heat", "warm")


def test_without_fan_control_only_the_temperature_shows(page, make_live, board):
    live = make_live(config_text=NO_FAN)
    page.set_viewport_size({"width": 400, "height": 800})
    page.goto(live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel.locator(".pi-temp")).to_have_text("52.3 °C")
    expect(panel.locator(".pi-row-fan")).to_be_hidden()
    expect(panel.locator(".fg-device-note")).to_contain_text("settings page")
    assert page.evaluate("document.documentElement.scrollWidth") <= 400


def test_fan_control_is_set_up_on_the_settings_page(page, make_live, board):
    live = make_live(config_text=NO_FAN)
    page.goto(live.url + "/settings")
    item = page.locator('.fg-settings-item[data-item="fan"]')
    expect(item.locator(".fg-settings-item-detail")).to_have_text("Off")
    item.click()
    card = page.locator(".fg-settings-fan")
    expect(card).to_contain_text("52.3 °C")
    expect(card.locator('[data-setting="on_at"] input')).to_be_disabled()
    card.get_by_label("Switch the fan by temperature").check()
    card.locator('[data-setting="on_at"] input').fill("50")
    card.locator('[data-setting="off_at"] input').fill("45")
    expect(item.locator(".fg-settings-item-detail")).to_have_text("On at 50 °C · off at 45 °C")
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_text("Saved. The display is updating.")
    saved = yaml.safe_load((live.config_dir / "foreground.yaml").read_text())
    assert saved["fan"] == {"pin": 14, "on_at": 50, "off_at": 45}
    assert live.app.extensions["foreground"].fan.snapshot()["running"] is True   # 52.3 is above 50


def test_an_off_temperature_above_the_on_one_is_not_saved(page, make_live, board):
    live = make_live(config_text=FAN)
    page.goto(live.url + "/settings")
    page.locator('.fg-settings-item[data-item="fan"]').click()
    card = page.locator(".fg-settings-fan")
    card.locator('[data-setting="off_at"] input').fill("70")
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_contain_text("below its on temperature")


def test_fahrenheit_converts_the_numbers_and_reaches_the_control_page(page, make_live, board):
    live = make_live(config_text=FAN)
    page.goto(live.url + "/settings")
    page.locator('.fg-settings-item[data-item="fan"]').click()
    card = page.locator(".fg-settings-fan")
    card.get_by_role("button", name="Fahrenheit (°F)").click()
    expect(card.locator('[data-setting="on_at"] input')).to_have_value("149")
    expect(card.locator('[data-setting="off_at"] input')).to_have_value("131")
    expect(card).to_contain_text("126.1 °F")
    expect(page.locator('.fg-settings-item[data-item="fan"] .fg-settings-item-detail')).to_have_text("On at 149 °F · off at 131 °F")
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_text("Saved. The display is updating.")
    assert yaml.safe_load((live.config_dir / "foreground.yaml").read_text())["temperature_unit"] == "F"
    page.goto(live.url + "/control")
    panel = page.locator(PANEL)
    expect(panel.locator(".pi-temp")).to_have_text("126.1 °F")
    expect(panel.locator(".fg-device-note")).to_have_text("Auto: on at 149 °F, off at 131 °F.")
