import sys

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR
from tests.test_now_playing_lyrics import OTHER, TRACK, Lrclib, entry

CONFIG = "widgets:\n  - {id: clock, col: 1, row: 1}\n  - {id: now-playing, col: 2, row: 1, settings: {lyrics: %s}}\n"
MANY = "".join(f"[{n // 60:02d}:{n % 60:02d}.00]line number {n // 5}\n" for n in range(5, 205, 5))


@pytest.fixture
def live_lyrics(make_live):
    def start(lyrics="true"):
        live = make_live(config_text=CONFIG % lyrics, widget_dirs=[PACKAGE_DIR / "widgets"])
        live.module = sys.modules["foreground_widget_now_playing"]
        live.lrclib = live.module.opener = Lrclib()
        live.module.spawn = lambda work: work()
        live.post = lambda event, data: requests.post(
            f"{live.url}/api/events/now-playing", json={"event": event, "data": data},
            headers={"Authorization": "Bearer secret"}, timeout=5).raise_for_status()
        return live
    return start


def frame(page):
    return page.frame_locator('.fg-card[data-instance="now-playing"] iframe')


def test_fullscreen_shows_timed_lyrics_and_follows_the_position(page, live_lyrics):
    live = live_lyrics()
    live.post("track", TRACK)
    live.post("audio", {"matched": True, "position": 11})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    expect(f.locator("html")).to_have_attribute("data-np-lyrics", "synced")
    expect(f.locator("html")).to_have_attribute("data-np-sync", "on")
    expect(f.locator(".np-line")).to_have_count(5)
    expect(f.locator('.np-line[data-state="current"]')).to_have_text("second line")
    expect(f.locator('.np-line[data-state="past"]')).to_have_text(["first line"])
    expect(f.locator(".np-lyrics")).to_be_visible()
    expect(f.locator(".np-recent")).to_be_hidden()
    live.post("audio", {"matched": True, "position": 21})      # the next sample: pushed, no reload
    expect(f.locator('.np-line[data-state="current"]')).to_have_text("the refrain", timeout=3000)


def test_the_current_line_is_scrolled_into_view(page, live_lyrics):
    live = live_lyrics()
    live.lrclib.results = [entry(synced=MANY)]
    live.post("track", TRACK)
    live.post("audio", {"matched": True, "position": 151})
    page.goto(live.url)
    f = frame(page)
    current = f.locator('.np-line[data-state="current"]')
    expect(current).to_have_text("line number 30")
    page.wait_for_timeout(1200)       # the card grows to the full screen and the lines glide
    box, line = f.locator(".np-lyrics").bounding_box(), current.bounding_box()
    assert box["y"] <= line["y"] and line["y"] + line["height"] <= box["y"] + box["height"]


def test_a_new_track_swaps_the_lyrics_and_forgets_the_position(page, live_lyrics):
    live = live_lyrics()
    live.post("track", TRACK)
    live.post("audio", {"matched": True, "position": 11})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator('.np-line[data-state="current"]')).to_have_text("second line")
    live.lrclib.results = [entry(synced="[00:01.00]<b>new song</b> opens\n[00:30.00]and goes on")]
    live.post("track", OTHER)
    expect(f.locator(".np-line")).to_have_text(["<b>new song</b> opens", "and goes on"], timeout=3000)   # as text, never markup
    expect(f.locator('.np-line[data-state="current"]')).to_have_count(0)
    expect(f.locator("html")).to_have_attribute("data-np-sync", "off")


def test_lyrics_without_timings_are_shown_without_a_current_line(page, live_lyrics):
    live = live_lyrics()
    live.lrclib.results = [entry(synced=None)]
    live.post("track", TRACK)
    live.post("audio", {"matched": True, "position": 11})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-np-lyrics", "plain")
    expect(f.locator(".np-line")).to_have_count(4)
    expect(f.locator(".np-line").first).to_be_visible()
    expect(f.locator('.np-line[data-state="current"]')).to_have_count(0)


def test_no_lyrics_leaves_recent_plays_in_place(page, live_lyrics):
    live = live_lyrics()
    live.lrclib.results = []
    live.post("track", OTHER)
    live.post("track", TRACK)
    live.post("audio", {"matched": True, "position": 11})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-np-lyrics", "none")
    expect(f.locator(".np-lyrics")).to_be_hidden()
    expect(f.locator(".np-recent")).to_be_visible()


def test_the_card_on_the_grid_shows_no_lyrics(page, live_lyrics):
    live = live_lyrics()
    live.post("track", TRACK)                    # no audio event, so the card stays on the grid
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-np-lyrics", "synced")
    expect(f.locator(".np-title")).to_have_text("Made Up Song")
    expect(f.locator(".np-lyrics")).to_be_hidden()


def test_with_the_setting_off_the_page_is_as_before(page, live_lyrics):
    live = live_lyrics("false")
    live.post("track", OTHER)
    live.post("track", TRACK)
    live.post("audio", {"matched": True, "position": 11})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-np-lyrics", "off")
    expect(f.locator(".np-lyrics")).to_be_hidden()
    expect(f.locator(".np-recent")).to_be_visible()
    assert live.lrclib.requests == []


def test_a_named_match_moves_the_lyrics_only_when_it_is_the_song_on_show(page, live_lyrics):
    live = live_lyrics()
    live.post("track", TRACK)
    live.post("audio", {"matched": True, "title": "Made Up Song", "artist": "The Examples", "position": 11})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator('.np-line[data-state="current"]')).to_have_text("second line")
    live.post("audio", {"matched": True, "title": "Another One", "artist": "The Examples", "position": 21})
    page.wait_for_timeout(600)
    expect(f.locator('.np-line[data-state="current"]')).to_have_text("second line")
    live.post("audio", {"matched": True, "title": "Made Up Song", "artist": "The Examples", "position": 21})
    expect(f.locator('.np-line[data-state="current"]')).to_have_text("the refrain", timeout=3000)


def test_the_next_song_on_the_side_and_its_lyrics_start_at_the_gap(page, make_live):
    from tests.test_now_playing_guess import SIDES
    from tests.test_widget_collection import Coda, row

    config = ("widgets:\n  - {id: clock, col: 1, row: 1}\n  - {id: now-playing, col: 2, row: 1, settings: {lyrics: true}}\n"
              "  - {id: collection, col: 3, row: 1, settings: {api_token: t0ken, doc: AbCdEfGh12}}\n")
    live = make_live(config_text=config, widget_dirs=[PACKAGE_DIR / "widgets"])
    np, col = sys.modules["foreground_widget_now_playing"], sys.modules["foreground_widget_collection"]
    np.opener = Lrclib([entry(synced="[00:00.50]the new song begins\n[00:40.00]and carries on")])
    np.spawn = col.spawn = lambda work: work()
    col.opener = Coda()
    col.opener.rows = [row("i-9", "Two Sides", "The Examples", SIDES, "2002")]
    col.tick()

    def post(event, data):
        requests.post(f"{live.url}/api/events/now-playing", json={"event": event, "data": data},
                      headers={"Authorization": "Bearer secret"}, timeout=5).raise_for_status()

    post("sound", {})
    post("track", {"title": "Flip Side", "artist": "The Examples", "album": "Two Sides", "art_url": None})
    post("audio", {"matched": True, "title": "Flip Side", "artist": "The Examples", "position": 205})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".np-title")).to_have_text("Flip Side")
    post("quiet", {"for": 1.0})
    post("sound", {"after": 3.0})
    expect(f.locator(".np-title")).to_have_text("Second Song", timeout=3000)
    expect(f.locator('.np-line[data-state="current"]')).to_have_text("the new song begins", timeout=3000)
    expect(f.locator(".np-unconfirmed")).to_be_hidden()
