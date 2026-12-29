"""The visualizer in a browser: MilkDrop drawn by Butterchurn on the card, full screen and as a sleep screen."""
import io

import pytest
import requests
from PIL import Image, ImageStat
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

CONFIG = """
widgets:
  - {id: clock, col: 1, row: 1}
  - {id: now-playing, col: 2, row: 1}
  - {id: visualizer, col: 3, row: 1, settings: {records: always, quality: low}}
"""
CARD = '.fg-card[data-instance="%s"]'
NO_WEBGL2 = """
(() => {
  const original = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {
    return kind === "webgl2" ? null : original.call(this, kind, ...rest);
  };
})();
"""


def frame(page):
    return page.frame_locator(CARD % "visualizer" + " iframe")


def colourful(png: bytes) -> bool:
    """More than a flat fill: the picture has some spread of brightness."""
    stat = ImageStat.Stat(Image.open(io.BytesIO(png)).convert("L"))
    return stat.stddev[0] > 4


@pytest.fixture
def display(page, make_live):
    live = make_live(config_text=CONFIG, widget_dirs=[PACKAGE_DIR / "widgets"])
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(live.url)
    page.wait_for_function("window.fgStreamOpen === true")   # an event before the stream opens would not move the cards
    page.live = live
    return page


def play(page, title="So What"):
    page.live.post_event("now-playing", "track", {"title": title, "artist": "Miles Davis"})
    page.live.post_event("now-playing", "audio", {"matched": True})


def test_the_card_waits_and_draws_nothing_while_nothing_plays(display):
    f = frame(display)
    expect(f.locator("html")).to_have_attribute("data-viz", "idle")
    expect(f.locator(".viz-idle-note")).to_have_text("Waiting for music")
    expect(f.locator("canvas")).to_have_count(0)


def test_a_record_takes_the_screen_and_milkdrop_draws(display):
    play(display)
    expect(display.locator(CARD % "visualizer")).to_have_attribute("data-state", "fullscreen")
    f = frame(display)
    expect(f.locator("html")).to_have_attribute("data-viz", "playing")
    expect(f.locator("html")).to_have_attribute("data-viz-source", "now-playing")
    expect(f.locator(".viz-source")).to_have_text("Record")
    expect(f.locator(".viz-title")).to_have_text("So What")
    expect(f.locator(".viz-artist")).to_have_text("Miles Davis")
    expect(f.locator("html")).to_have_attribute("data-viz-caption", "on")
    canvas = f.locator("canvas.viz-canvas")
    expect(canvas).to_have_count(1)
    display.wait_for_function("""() => {
      const c = document.querySelector('.fg-card[data-instance="visualizer"] iframe').contentDocument.querySelector('canvas.viz-canvas');
      return c && c.dataset.preset && c.width > 300;
    }""")
    width = canvas.evaluate("c => c.width")
    assert 0.3 < width / 1280 < 0.5          # low quality: 40% of the screen, scaled up
    display.wait_for_timeout(1500)
    assert colourful(canvas.screenshot())


def test_back_on_the_card_it_keeps_drawing_on_the_same_canvas(display):
    # A track alone: the visualizer hears it, Now Playing does not claim (only audio does), so a Dismiss leaves the grid.
    display.live.post_event("now-playing", "track", {"title": "So What", "artist": "Miles Davis"})
    expect(display.locator(CARD % "visualizer")).to_have_attribute("data-state", "fullscreen")
    f = frame(display)
    expect(f.locator("canvas.viz-canvas")).to_have_count(1)
    f.locator("canvas.viz-canvas").evaluate("c => { c.dataset.old = '1'; }")
    requests.post(display.live.url + "/api/control/dismiss", timeout=5)
    expect(display.locator(CARD % "visualizer")).to_have_attribute("data-state", "card")
    # Still playing: the card keeps drawing, the same canvas, smaller and slower.
    expect(f.locator("canvas.viz-canvas[data-old]")).to_have_count(1)
    expect(f.locator("html")).to_have_attribute("data-viz", "playing")
    display.wait_for_function("""() => {
      const c = document.querySelector('.fg-card[data-instance="visualizer"] iframe').contentDocument.querySelector('canvas.viz-canvas');
      return c.width < 300;
    }""")   # low quality at card size


def test_without_webgl2_the_card_says_so(page, make_live):
    page.add_init_script(NO_WEBGL2)
    live = make_live(config_text=CONFIG, widget_dirs=[PACKAGE_DIR / "widgets"])
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-viz", "unsupported")
    expect(f.locator(".viz-idle-note")).to_contain_text("WebGL 2")


def test_the_visualizer_sleep_screen_draws_calm_presets(page, make_live):
    live = make_live(config_text="widgets:\n  - {id: clock, col: 1, row: 1}\n", widget_dirs=[PACKAGE_DIR / "widgets"])
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(live.url + "/?sleep=visualizer")
    expect(page.locator("html")).to_have_attribute("data-sleep", "visualizer")
    canvas = page.locator(".fg-sleep-milk canvas")
    expect(canvas).to_have_count(1)
    page.wait_for_function("() => { const c = document.querySelector('.fg-sleep-milk canvas'); return c && c.dataset.preset; }")
    calm = page.evaluate("() => Object.keys(window.fgMilkdropPresets.calm)")
    assert canvas.get_attribute("data-preset") in calm
    assert float(page.locator(".fg-sleep-milk").evaluate("e => getComputedStyle(e).opacity")) == pytest.approx(0.6)
    page.wait_for_timeout(1500)
    assert colourful(canvas.screenshot())


def test_the_sleep_screen_falls_back_to_the_starfield_without_webgl2(page, make_live):
    page.add_init_script(NO_WEBGL2)
    live = make_live(config_text="widgets:\n  - {id: clock, col: 1, row: 1}\n", widget_dirs=[PACKAGE_DIR / "widgets"])
    page.goto(live.url + "/?sleep=visualizer")
    expect(page.locator("html")).to_have_attribute("data-sleep", "starfield")
    expect(page.locator(".fg-sleep-sky")).to_be_visible()
    expect(page.locator(".fg-sleep-milk canvas")).to_have_count(0)


def levels(phase=0.0):
    """One batch as record-pi sends it: two frames of a loud 60 Hz tone, 128 points a channel."""
    import base64
    import math

    def channel(shift):
        values = [int(100 * math.sin(2 * math.pi * (i / 128 * 1.4 + phase + shift))) & 0xFF for i in range(128)]
        return base64.b64encode(bytes(values)).decode("ascii")

    return {"rate": 20, "frames": [{"l": channel(0), "r": channel(0.1), "hi": 0.3}, {"l": channel(0.05), "r": channel(0.15), "hi": 0.1}]}


def test_the_live_sound_from_record_pi_drives_the_presets(display):
    play(display)
    f = frame(display)
    expect(f.locator("canvas.viz-canvas")).to_have_count(1)
    expect(f.locator("html")).to_have_attribute("data-viz-live", "false")
    for step in range(20):                       # two seconds of live sound, as record-pi posts it
        display.live.post_event("visualizer", "levels", levels(step / 10))
        display.wait_for_timeout(100)
        if step == 10:
            expect(f.locator("html")).to_have_attribute("data-viz-live", "true")
            expect(f.locator("canvas.viz-canvas")).to_have_attribute("data-live", "true")
    assert requests.get(display.live.url + "/api/widgets/visualizer/state", timeout=5).json()["live"] is True
    # Stopped: back to the made-up beat within half a second or so.
    expect(f.locator("html")).to_have_attribute("data-viz-live", "false", timeout=3000)
    expect(f.locator("canvas.viz-canvas[data-live]")).to_have_count(0)


def test_nonsense_levels_are_ignored(display):
    play(display)
    f = frame(display)
    expect(f.locator("canvas.viz-canvas")).to_have_count(1)
    for bad in ({"frames": "x"}, {"frames": [{"l": "not base64!", "r": 5, "hi": "loud"}]}, {"rate": 1e9, "frames": [None, 3]}):
        display.live.post_event("visualizer", "levels", bad)
    display.wait_for_timeout(600)
    expect(f.locator("html")).to_have_attribute("data-viz-live", "false")
    expect(f.locator("html")).to_have_attribute("data-viz", "playing")


def test_one_preset_can_be_kept(page, make_live):
    config = CONFIG.replace("quality: low", 'quality: low, preset_seconds: 5, preset: "Geiss - Waterfall"')
    page.live = make_live(config_text=config, widget_dirs=[PACKAGE_DIR / "widgets"])
    page.goto(page.live.url)
    page.wait_for_function("window.fgStreamOpen === true")
    play(page)
    expect(frame(page).locator("canvas.viz-canvas")).to_have_attribute("data-preset", "Geiss - Waterfall")
    page.wait_for_timeout(7000)                      # past preset_seconds, 5
    expect(frame(page).locator("canvas.viz-canvas")).to_have_attribute("data-preset", "Geiss - Waterfall")
