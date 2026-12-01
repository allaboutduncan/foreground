import base64
import re
import sys
import time

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR
from tests.test_widget_lastfm import LastFm, track

CONFIG = """
widgets:
  - {id: lastfm, col: 1, row: 1, width: 2, settings: {username: rj, api_key: k, recent_count: 3, carousel_seconds: 2}}
  - {id: lastfm, col: 3, row: 1}
"""
ART = "https://lastfm.freetls.fastly.net/i/u/300x300/abc.jpg"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


@pytest.fixture
def live_fm(make_live, page):
    live = make_live(config_text=CONFIG, widget_dirs=[PACKAGE_DIR / "widgets"])
    live.module = sys.modules["foreground_widget_lastfm"]
    live.fm = live.module.opener = LastFm()
    live.asked_for = []

    def art(route):
        live.asked_for.append(route.request.url)
        if "/770x0/" in route.request.url:
            route.fulfill(status=404)  # the larger size is not always there
        else:
            route.fulfill(status=200, content_type="image/png", body=PNG)

    page.route("https://lastfm.freetls.fastly.net/**", art)

    def play(tracks, **durations):
        live.fm.tracks, live.fm.durations = tracks, {k.replace("_", " "): v for k, v in durations.items()}
        live.module.poll(force=True)

    live.play = play
    return live


def frame(page, instance="lastfm"):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def test_playing_track_shows_details_art_and_progress(page, live_fm):
    start = int(time.time()) - 60
    live_fm.play([track("Pelota"), track("Pelota", uts=start), track("First Class", uts=start - 300)], Pelota=200000)
    page.goto(live_fm.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-lfm-state", "playing")
    expect(f.locator(".lfm-label-text")).to_have_text("Now playing")
    expect(f.locator(".lfm-title")).to_have_text("Pelota")
    expect(f.locator(".lfm-artist")).to_have_text("Khruangbin")
    expect(f.locator(".lfm-album")).to_have_text("Mordechai")
    expect(f.locator(".lfm-art-img")).to_be_visible()
    expect(f.locator(".lfm-art-img")).to_have_attribute("src", ART)  # fell back from the larger size
    assert any("/770x0/" in url for url in live_fm.asked_for)
    expect(f.locator(".lfm-bg-layer[data-on='true']")).to_have_css("background-image", re.compile(re.escape(ART)))
    expect(f.locator(".lfm-progress")).to_have_attribute("data-progress", "known")
    expect(f.locator(".lfm-elapsed")).to_have_text(re.compile(r"^1:0\d$"))
    expect(f.locator(".lfm-duration")).to_have_text("3:20")
    width = f.locator(".lfm-fill").evaluate("e => e.getBoundingClientRect().width / e.parentElement.getBoundingClientRect().width")
    assert 0.25 < width < 0.4
    expect(f.locator(".lfm-eq")).to_be_visible()
    expect(f.locator(".lfm-dots")).to_be_hidden()


def test_progress_is_shown_as_unknown_when_the_start_is_not_known(page, live_fm):
    live_fm.play([track("Pelota")], Pelota=200000)
    page.goto(live_fm.url)
    f = frame(page)
    expect(f.locator(".lfm-progress")).to_have_attribute("data-progress", "unknown")
    expect(f.locator(".lfm-elapsed")).to_have_text("")
    expect(f.locator(".lfm-duration")).to_have_text("3:20")


def test_a_new_track_appears_without_reloading(page, live_fm):
    live_fm.play([track("Pelota")])
    page.goto(live_fm.url)
    f = frame(page)
    expect(f.locator(".lfm-title")).to_have_text("Pelota")
    live_fm.play([track("<i>Time</i>", artist="A & B", image=""), track("Pelota", uts=int(time.time()) - 200)])
    expect(f.locator(".lfm-title")).to_have_text("<i>Time</i>", timeout=3000)  # drawn as text, and pushed, not polled
    expect(f.locator(".lfm-artist")).to_have_text("A & B")
    expect(f.locator(".lfm-art-img")).to_be_hidden()
    expect(f.locator(".lfm-elapsed")).to_have_text(re.compile(r"^0:0\d$"))


def test_with_nothing_playing_recent_tracks_take_turns(page, live_fm):
    now = int(time.time())
    live_fm.play([track("One", uts=now - 600), track("Two", uts=now - 7200), track("Three", uts=now - 90000), track("Four", uts=now - 99000)])
    page.goto(live_fm.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-lfm-state", "recent")
    expect(f.locator(".lfm-title")).to_have_text("One")
    expect(f.locator(".lfm-label-text")).to_have_text("Played 10 min ago")
    expect(f.locator(".lfm-progress")).to_be_hidden()
    expect(f.locator(".lfm-eq")).to_be_hidden()
    expect(f.locator(".lfm-dot")).to_have_count(3)
    expect(f.locator(".lfm-dot[data-on='true']")).to_have_count(1)
    expect(f.locator(".lfm-title")).to_have_text("Two", timeout=4000)
    expect(f.locator(".lfm-label-text")).to_have_text("Played 2 hr ago")
    expect(f.locator(".lfm-title")).to_have_text("Three", timeout=4000)
    expect(f.locator(".lfm-label-text")).to_have_text("Played yesterday")
    expect(f.locator(".lfm-title")).to_have_text("One", timeout=4000)


def test_fullscreen_keeps_the_same_frame_and_details(page, live_fm):
    live_fm.play([track("Pelota")])
    page.goto(live_fm.url)
    f = frame(page)
    expect(f.locator(".lfm-title")).to_have_text("Pelota")
    f.locator("html").evaluate("e => { e.dataset.kept = 'yes' }")
    requests.post(live_fm.url + "/api/control/show", json={"instance_id": "lastfm"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    expect(f.locator("html")).to_have_attribute("data-kept", "yes")
    expect(f.locator(".lfm-title")).to_be_visible()


def test_card_without_settings_says_what_to_add(page, live_fm):
    page.goto(live_fm.url)
    f = frame(page, "lastfm-2")
    expect(f.locator("html")).to_have_attribute("data-lfm-state", "setup")
    expect(f.locator(".lfm-empty")).to_have_text("Add your Last.fm username and API key in Settings")
    expect(f.locator(".lfm-body")).to_be_hidden()


def test_nothing_playing_and_nothing_recent_says_so(page, live_fm):
    live_fm.play([])
    page.goto(live_fm.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-lfm-state", "idle")
    expect(f.locator(".lfm-empty")).to_have_text("Nothing playing")
