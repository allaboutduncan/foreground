import base64
import re
import sys

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR
from tests.test_widget_jellyfin import BASE, Jellyfin, episode, session, song

CONFIG = """
widgets:
  - {id: jellyfin, col: 1, row: 1, width: 2, settings: {address: 10.0.0.7, api_key: k, recent_count: 3, carousel_seconds: 2}}
  - {id: jellyfin, col: 3, row: 1}
"""
ART = BASE + "/Items/alb1/Images/Primary?maxHeight=770&quality=90&tag=tagA"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


@pytest.fixture
def live_jf(make_live, page):
    live = make_live(config_text=CONFIG, widget_dirs=[PACKAGE_DIR / "widgets"])
    live.module = sys.modules["foreground_widget_jellyfin"]
    live.jf = live.module.opener = Jellyfin()
    page.route(BASE + "/**", lambda route: route.fulfill(status=200, content_type="image/png", body=PNG))

    def play(sessions, items=()):
        live.jf.sessions, live.jf.items = list(sessions), list(items)
        live.module.poll(force=True)

    live.play = play
    return live


def frame(page, instance="jellyfin"):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def test_playing_item_shows_details_art_and_progress(page, live_jf):
    live_jf.play([session(song(), position=60)])
    page.goto(live_jf.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-jf-state", "playing")
    expect(f.locator(".jf-label-text")).to_have_text("Now playing")
    expect(f.locator(".jf-title")).to_have_text("Pelota")
    expect(f.locator(".jf-artist")).to_have_text("Khruangbin")
    expect(f.locator(".jf-album")).to_have_text("Mordechai")
    expect(f.locator(".jf-art-img")).to_be_visible()
    expect(f.locator(".jf-art-img")).to_have_attribute("src", ART)
    expect(f.locator(".jf-bg-layer[data-on='true']")).to_have_css("background-image", re.compile(re.escape("alb1/Images/Primary")))
    expect(f.locator(".jf-progress")).to_have_attribute("data-progress", "known")
    expect(f.locator(".jf-elapsed")).to_have_text(re.compile(r"^1:0\d$"))
    expect(f.locator(".jf-duration")).to_have_text("3:20")
    expect(f.locator(".jf-eq")).to_be_visible()


def test_pausing_stops_the_clock_and_a_new_item_appears_without_reloading(page, live_jf):
    live_jf.play([session(song(), position=60)])
    page.goto(live_jf.url)
    f = frame(page)
    expect(f.locator(".jf-title")).to_have_text("Pelota")
    live_jf.play([session(song(), position=95, paused=True)])
    expect(f.locator("html")).to_have_attribute("data-jf-state", "paused", timeout=3000)
    expect(f.locator(".jf-label-text")).to_have_text("Paused")
    expect(f.locator(".jf-elapsed")).to_have_text("1:35")
    expect(f.locator(".jf-eq")).to_be_hidden()
    page.wait_for_timeout(2200)
    expect(f.locator(".jf-elapsed")).to_have_text("1:35")
    live_jf.play([session(episode(Name="<b>Boat</b>", SeriesPrimaryImageTag=None, ImageTags={}), position=3700)])
    expect(f.locator(".jf-title")).to_have_text("<b>Boat</b>", timeout=3000)  # drawn as text
    expect(f.locator(".jf-artist")).to_have_text("Sunny")
    expect(f.locator(".jf-album")).to_have_text("Season 6 · Episode 3")
    expect(f.locator(".jf-art-img")).to_be_hidden()
    expect(f.locator(".jf-duration")).to_have_text("22:00")


def test_with_nothing_playing_recent_items_take_turns(page, live_jf):
    live_jf.play([], [song("One", "a", played="2026-11-01T00:00:00Z"), song("Two", "b", played="2026-10-01T00:00:00Z")])
    page.goto(live_jf.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-jf-state", "recent")
    expect(f.locator(".jf-title")).to_have_text("One")
    expect(f.locator(".jf-label-text")).to_have_text(re.compile(r"^Played \d+ days ago$"))
    expect(f.locator(".jf-progress")).to_be_hidden()
    expect(f.locator(".jf-dot")).to_have_count(2)
    expect(f.locator(".jf-title")).to_have_text("Two", timeout=4000)
    expect(f.locator(".jf-title")).to_have_text("One", timeout=4000)


def test_fullscreen_keeps_the_same_frame(page, live_jf):
    live_jf.play([session(song())])
    page.goto(live_jf.url)
    f = frame(page)
    expect(f.locator(".jf-title")).to_have_text("Pelota")
    f.locator("html").evaluate("e => { e.dataset.kept = 'yes' }")
    requests.post(live_jf.url + "/api/control/show", json={"instance_id": "jellyfin"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    expect(f.locator("html")).to_have_attribute("data-kept", "yes")
    expect(f.locator(".jf-title")).to_be_visible()


def test_messages_for_no_settings_and_nothing_to_show(page, live_jf):
    live_jf.play([])
    page.goto(live_jf.url)
    expect(frame(page).locator("html")).to_have_attribute("data-jf-state", "idle")
    expect(frame(page).locator(".jf-empty")).to_have_text("Nothing playing")
    other = frame(page, "jellyfin-2")
    expect(other.locator("html")).to_have_attribute("data-jf-state", "setup")
    expect(other.locator(".jf-empty")).to_have_text("Add your Jellyfin address and API key in Settings")
