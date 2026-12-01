import io
import json
import re
import sys
import urllib.error
from pathlib import Path

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

BUILTIN_WIDGETS = PACKAGE_DIR / "widgets"
FIXTURE = Path(__file__).parent.parent / "fixtures" / "open_meteo.json"

CONFIG = """
widgets:
  - {id: weather, col: 1, row: 1, settings: {latitude: 1.5, longitude: 2.5, label: Home}}
  - {id: weather, col: 2, row: 1, settings: {latitude: 1.5, longitude: 2.5, backdrop: false}}
"""
WHITE = "rgb(255, 255, 255)"


@pytest.fixture
def make_weather(make_live):
    def make(config_text=CONFIG):
        live = make_live(config_text=config_text, widget_dirs=[BUILTIN_WIDGETS])
        live.payload = json.loads(FIXTURE.read_text())  # weather code 3 (overcast), daytime
        live.fail = False

        def opener(url, timeout=None):
            if live.fail:
                raise urllib.error.URLError("network is down")
            return io.BytesIO(json.dumps(live.payload).encode())

        sys.modules["foreground_widget_weather"].opener = opener
        return live

    return make


@pytest.fixture
def live_weather(make_weather):
    return make_weather()


def frame(page, instance):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def root(page, instance):
    return frame(page, instance).locator("html")


def test_backdrop_follows_the_conditions(page, live_weather):
    page.goto(live_weather.url)
    expect(root(page, "weather")).to_have_attribute("data-weather-backdrop", "on")
    expect(root(page, "weather")).to_have_attribute("data-condition", "cloudy")
    expect(root(page, "weather")).to_have_attribute("data-daylight", "day")
    backdrop = frame(page, "weather").locator(".weather-backdrop")
    expect(backdrop).to_be_visible()
    assert "gradient" in backdrop.evaluate("e => getComputedStyle(e).backgroundImage")
    expect(backdrop.locator(".weather-shape")).to_have_count(3)
    expect(frame(page, "weather").locator(".weather-temp")).to_have_text("41°")


def test_night_is_reported_and_gets_its_own_gradient(page, live_weather):
    live_weather.payload["current"].update(weather_code=0, is_day=0)
    page.goto(live_weather.url)
    expect(root(page, "weather")).to_have_attribute("data-condition", "clear")
    expect(root(page, "weather")).to_have_attribute("data-daylight", "night")
    backdrop = frame(page, "weather").locator(".weather-backdrop")
    expect(backdrop).to_be_visible()
    assert "rgb(29, 50, 112)" in backdrop.evaluate("e => getComputedStyle(e).backgroundImage")  # --fg-weather-clear-night-from


# One weather code per condition, with the first colour of that condition's daytime gradient in theme.css.
@pytest.mark.parametrize("code, starts_with", [
    (0, "rgb(236, 111, 94)"), (2, "rgb(58, 139, 230)"), (3, "rgb(99, 133, 173)"), (45, "rgb(111, 124, 140)"),
    (61, "rgb(42, 51, 88)"), (65, "rgb(35, 42, 74)"), (66, "rgb(75, 93, 130)"), (71, "rgb(240, 160, 82)"),
    (95, "rgb(51, 40, 90)"),
])
def test_every_condition_paints_its_own_gradient(page, live_weather, code, starts_with):
    live_weather.payload["current"]["weather_code"] = code
    page.goto(live_weather.url)
    backdrop = frame(page, "weather").locator(".weather-backdrop")
    expect(backdrop).to_be_visible()
    image = backdrop.evaluate("e => getComputedStyle(e).backgroundImage")
    assert image.startswith("linear-gradient(110deg, " + starts_with), image


def test_setting_off_leaves_the_plain_card(page, live_weather):
    page.goto(live_weather.url)
    expect(root(page, "weather-2")).to_have_attribute("data-weather-backdrop", "off")
    expect(root(page, "weather-2")).to_have_attribute("data-condition", "cloudy")
    expect(frame(page, "weather-2").locator(".weather-backdrop")).to_be_hidden()
    expect(frame(page, "weather-2").locator(".weather-temp")).not_to_have_css("color", WHITE)
    expect(root(page, "weather")).to_have_attribute("data-weather-backdrop", "on")


def test_unknown_code_leaves_the_plain_card(page, live_weather):
    live_weather.payload["current"]["weather_code"] = 1234
    page.goto(live_weather.url)
    expect(root(page, "weather")).to_have_attribute("data-weather-backdrop", "off")
    expect(root(page, "weather")).to_have_attribute("data-condition", "unknown")
    expect(frame(page, "weather").locator(".weather-backdrop")).to_be_hidden()
    expect(frame(page, "weather").locator(".weather-temp")).to_have_text("41°")


def test_no_forecast_leaves_the_plain_card(page, live_weather):
    live_weather.fail = True
    page.goto(live_weather.url)
    f = frame(page, "weather")
    expect(f.locator(".weather-error")).to_have_text("Weather is unavailable")
    expect(root(page, "weather")).to_have_attribute("data-weather-backdrop", "off")
    expect(f.locator(".weather-backdrop")).to_be_hidden()
    assert root(page, "weather").get_attribute("data-condition") is None
    assert root(page, "weather").get_attribute("data-daylight") is None


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_text_on_the_backdrop_is_the_weather_text_colour_in_every_theme(page, make_weather, theme):
    # Instrument colours the label with the accent, Marquee does when fullscreen; on the backdrop both must stay readable.
    live = make_weather(f"theme: {theme}\n" + CONFIG)
    page.goto(live.url)
    f = frame(page, "weather")
    expect(f.locator(".weather-label")).to_have_text("Home")
    on_backdrop = re.compile(r"^rgba?\(255, 255, 255(, 0\.85)?\)$")  # --fg-weather-text or --fg-weather-text-muted
    for selector in (".weather-label", ".weather-temp", ".weather-summary", ".weather-range"):
        expect(f.locator(selector)).to_have_css("color", on_backdrop)
    requests.post(live.url + "/api/control/show", json={"instance_id": "weather"}, timeout=5)
    expect(root(page, "weather")).to_have_attribute("data-view", "fullscreen")
    for selector in (".weather-label", ".weather-temp", ".day-name >> nth=0", ".day-low >> nth=0"):
        expect(f.locator(selector)).to_have_css("color", on_backdrop)
    expect(f.locator(".weather-backdrop")).to_be_visible()
    # The backdrop covers the whole widget, whatever padding the theme gives the body.
    w, h, bw, bh = f.locator(".weather-backdrop").evaluate(
        "e => [e.offsetWidth, e.offsetHeight, document.body.clientWidth, document.body.clientHeight]")
    assert (w, h) == (bw, bh)
