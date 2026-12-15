"""The display's sleep layer: black, a drifting logo or a starfield, under any takeover."""
import time

import pytest
import requests
from playwright.sync_api import expect

TWO_PLACED = "widgets:\n  - {id: good-backend, col: 1, row: 1}\n  - {id: scheduled, col: 2, row: 1}\n"

SLEEPY = "sleep: {show: logo, times: [{start: '22:30', end: '07:00'}]}\n" + TWO_PLACED
CARD = '.fg-card[data-instance="%s"]'


def asleep(live):
    return requests.get(live.url + "/api/state", timeout=5).json()["sleep"]["asleep"]


def mark_frames(page):
    page.evaluate("() => document.querySelectorAll('iframe').forEach(f => { f.contentWindow.__mark = 1; })")
    return page.evaluate("() => Array.from(document.querySelectorAll('iframe')).map(f => f.src)")


def frames_unchanged(page, sources):
    assert page.evaluate("() => Array.from(document.querySelectorAll('iframe')).map(f => f.contentWindow.__mark)") == [1] * len(sources)
    assert page.evaluate("() => Array.from(document.querySelectorAll('iframe')).map(f => f.src)") == sources


def test_awake_shows_the_grid(page, make_live, sleep_clock):
    live = make_live(SLEEPY)
    page.goto(live.url + "/")
    expect(page.locator(CARD % "good-backend")).to_be_visible()
    expect(page.locator(".fg-sleep")).to_be_hidden()
    assert page.locator("html").get_attribute("data-sleep") is None


def test_opening_the_display_mid_sleep_is_asleep(page, make_live, sleep_clock):   # Review Focus 3
    sleep_clock.set("2026-12-04 23:00")
    live = make_live(SLEEPY)
    page.goto(live.url + "/")
    expect(page.locator("html")).to_have_attribute("data-sleep", "logo")
    expect(page.locator(".fg-sleep")).to_be_visible()
    expect(page.locator(".fg-sleep-logo")).to_be_visible()
    picture = page.locator(".fg-sleep-logo img")
    expect(picture).to_have_attribute("alt", "Foreground")
    page.wait_for_function("() => document.querySelector('.fg-sleep-logo img').naturalWidth > 0")
    expect(page.locator(".fg-sleep-sky")).to_be_hidden()


def test_sleep_starts_and_ends_without_reloading_widgets(page, make_live, sleep_clock):
    sleep_clock.set("2026-12-04 22:00")
    live = make_live(SLEEPY)
    page.goto(live.url + "/")
    page.wait_for_function("() => window.fgStreamOpen === true")
    expect(page.locator("iframe")).to_have_count(2)
    sources = mark_frames(page)
    sleep_clock.set("2026-12-04 22:30")
    expect(page.locator("html")).to_have_attribute("data-sleep", "logo")
    expect(page.locator(".fg-sleep")).to_be_visible()
    sleep_clock.set("2026-12-05 07:00")
    expect(page.locator("html")).not_to_have_attribute("data-sleep", "logo")
    expect(page.locator(".fg-sleep")).to_be_hidden()
    assert page.locator("html").get_attribute("data-sleep") is None
    frames_unchanged(page, sources)


def test_a_takeover_shows_over_sleep_and_sleep_returns(page, make_live, sleep_clock):
    sleep_clock.set("2026-12-04 23:00")
    live = make_live(SLEEPY)
    page.goto(live.url + "/")
    expect(page.locator("html")).to_have_attribute("data-sleep", "logo")
    page.wait_for_function("() => window.fgStreamOpen === true")
    sources = mark_frames(page)
    live.post_event("good-backend", "ping", {"n": 1})
    expect(page.locator(CARD % "good-backend")).to_have_attribute("data-state", "fullscreen")
    expect(page.locator(".fg-sleep")).to_be_hidden()
    assert page.locator("html").get_attribute("data-sleep") is None
    requests.post(live.url + "/api/focus/release", json={"instance_id": "good-backend"}, timeout=5)
    expect(page.locator("html")).to_have_attribute("data-sleep", "logo")
    expect(page.locator(".fg-sleep")).to_be_visible()
    frames_unchanged(page, sources)


def test_sleep_ending_during_a_takeover_leaves_the_grid(page, make_live, sleep_clock):   # Review Focus 4
    sleep_clock.set("2026-12-04 23:00")
    live = make_live(SLEEPY)
    page.goto(live.url + "/")
    expect(page.locator("html")).to_have_attribute("data-sleep", "logo")
    page.wait_for_function("() => window.fgStreamOpen === true")
    live.post_event("good-backend", "ping", {"n": 1})
    expect(page.locator(CARD % "good-backend")).to_have_attribute("data-state", "fullscreen")
    sleep_clock.set("2026-12-05 07:01")
    deadline = time.time() + 5
    while asleep(live) and time.time() < deadline:
        time.sleep(0.1)
    assert asleep(live) is False
    requests.post(live.url + "/api/focus/release", json={"instance_id": "good-backend"}, timeout=5)
    expect(page.locator(CARD % "good-backend")).to_have_attribute("data-state", "card")
    page.wait_for_timeout(600)   # longer than the fade: nothing comes back
    assert page.locator("html").get_attribute("data-sleep") is None
    expect(page.locator(".fg-sleep")).to_be_hidden()


def test_a_pin_from_before_is_dropped_when_sleep_starts(page, make_live, sleep_clock):
    sleep_clock.set("2026-12-04 22:00")
    live = make_live(SLEEPY)
    page.goto(live.url + "/")
    page.wait_for_function("() => window.fgStreamOpen === true")
    requests.post(live.url + "/api/control/show", json={"instance_id": "scheduled"}, timeout=5)
    expect(page.locator(CARD % "scheduled")).to_have_attribute("data-state", "fullscreen")
    sleep_clock.set("2026-12-04 22:30")
    expect(page.locator("html")).to_have_attribute("data-sleep", "logo")
    expect(page.locator(CARD % "scheduled")).to_have_attribute("data-state", "card")


def test_the_logo_moves_and_stays_on_screen(page, make_live, sleep_clock):
    live = make_live(SLEEPY)
    page.goto(live.url + "/?sleep=logo")
    expect(page.locator("html")).to_have_attribute("data-sleep", "logo")
    logo = page.locator(".fg-sleep-logo")
    expect(logo).to_be_visible()
    page.wait_for_timeout(500)   # let the fade finish
    viewport = page.viewport_size

    def inside(box):
        return box["x"] >= -1 and box["y"] >= -1 and box["x"] + box["width"] <= viewport["width"] + 1 and box["y"] + box["height"] <= viewport["height"] + 1

    first = logo.bounding_box()
    page.wait_for_timeout(700)
    second = logo.bounding_box()
    assert (first["x"], first["y"]) != (second["x"], second["y"])
    assert inside(first) and inside(second)
    colours = page.evaluate("""() => {
        const probe = document.createElement('div');
        probe.style.color = 'var(--fg-sleep-bg)';
        document.body.appendChild(probe);
        const bg = getComputedStyle(probe).color;
        probe.remove();
        return [getComputedStyle(document.querySelector('.fg-sleep-logo')).color, bg];
    }""")
    assert colours[0] != colours[1]


def test_the_logo_bounces_off_the_edges_and_changes_colour(page, make_live, sleep_clock):
    live = make_live(SLEEPY)
    page.set_viewport_size({"width": 500, "height": 300})
    page.goto(live.url + "/?sleep=logo")
    logo = page.locator(".fg-sleep-logo")
    expect(logo).to_be_visible()
    first = page.evaluate("() => getComputedStyle(document.querySelector('.fg-sleep-logo')).color")
    page.wait_for_function(
        "(first) => getComputedStyle(document.querySelector('.fg-sleep-logo')).color !== first", arg=first, timeout=20000
    )
    for _ in range(5):
        box = logo.bounding_box()
        assert box["x"] >= -1 and box["y"] >= -1 and box["x"] + box["width"] <= 501 and box["y"] + box["height"] <= 301
        page.wait_for_timeout(300)


def _sky(page):
    return page.evaluate("""() => {
        const canvas = document.querySelector('.fg-sleep-sky');
        const data = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data;
        const colours = new Set();
        let bright = 0;
        for (let i = 0; i < data.length; i += 4) {
            colours.add(data[i] + ',' + data[i + 1] + ',' + data[i + 2]);
            if (data[i] + data[i + 1] + data[i + 2] > 300) bright++;
        }
        let hash = 0;
        for (let i = 0; i < data.length; i += 97) hash = (hash * 31 + data[i]) | 0;
        return {width: canvas.width, colours: colours.size, bright: bright, hash: hash};
    }""")


def test_the_starfield_draws_sky_and_stars(page, make_live, sleep_clock):
    live = make_live(SLEEPY)
    page.goto(live.url + "/?sleep=starfield")
    expect(page.locator("html")).to_have_attribute("data-sleep", "starfield")
    expect(page.locator(".fg-sleep-sky")).to_be_visible()
    expect(page.locator(".fg-sleep-logo")).to_be_hidden()
    page.wait_for_timeout(500)
    first = _sky(page)
    assert first["width"] > 0 and first["colours"] > 1 and first["bright"] >= 50
    page.wait_for_timeout(1000)
    assert _sky(page)["hash"] != first["hash"]


def test_black_is_black(page, make_live, sleep_clock):
    live = make_live(SLEEPY)
    page.goto(live.url + "/?sleep=black")
    layer = page.locator(".fg-sleep")
    expect(layer).to_be_visible()
    expect(layer).to_have_css("background-color", "rgb(0, 0, 0)")
    expect(page.locator(".fg-sleep-logo")).to_be_hidden()
    expect(page.locator(".fg-sleep-sky")).to_be_hidden()


def test_an_unknown_preview_is_ignored(page, make_live, sleep_clock):
    live = make_live(SLEEPY)
    page.goto(live.url + "/?sleep=disco")
    expect(page.locator(CARD % "good-backend")).to_be_visible()
    expect(page.locator(".fg-sleep")).to_be_hidden()
    assert page.locator("html").get_attribute("data-sleep") is None


def test_the_layer_covers_failed_widget_cards(page, live):
    page.goto(live.url + "/?sleep=black")
    expect(page.locator(".fg-failures .fg-card")).to_have_count(2)
    expect(page.locator(".fg-sleep")).to_be_visible()
    page.wait_for_timeout(500)   # let the fade finish
    covered = page.evaluate("""() => {
        const box = document.querySelector('.fg-failures').getBoundingClientRect();
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return !!hit && !!hit.closest('.fg-sleep');
    }""")
    assert covered


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_each_theme_and_light_appearance_keep_sleep_dark(page, make_live, theme):
    live = make_live(f"theme: {theme}\nappearance: light\n" + TWO_PLACED)
    page.goto(live.url + "/?sleep=black")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.locator(".fg-sleep")).to_have_css("background-color", "rgb(0, 0, 0)")
