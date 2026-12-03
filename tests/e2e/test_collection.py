import json
import re
import sys
import time

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR
from tests.test_widget_collection import DOC, Coda

CONFIG = ("widgets:\n  - {id: now-playing, col: 1, row: 1}\n"
          "  - {id: collection, col: 2, row: 1, width: 2, settings: %s}\n")
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0000003010100c9fe92ef0000000049454e44ae426082")


@pytest.fixture
def live_collection(make_live, page):
    def start(settings=None):
        settings = {"api_token": "t0ken", "doc": DOC} if settings is None else settings
        live = make_live(config_text=CONFIG % json.dumps(settings), widget_dirs=[PACKAGE_DIR / "widgets"])
        live.module = sys.modules["foreground_widget_collection"]
        live.coda = live.module.opener = Coda()
        live.module.spawn = lambda work: work()
        page.route("https://codahosted.io/**", lambda route: route.fulfill(status=200, content_type="image/png", body=PNG))
        live.play = lambda title, **data: requests.post(
            f"{live.url}/api/events/now-playing", json={"event": "track", "data": dict({"title": title, "artist": "The Examples"}, **data)},
            headers={"Authorization": "Bearer secret"}, timeout=5).raise_for_status()
        return live
    return start


def frame(page):
    return page.frame_locator('.fg-card[data-instance="collection"] iframe')


def test_with_nothing_playing_the_card_lists_recent_and_most_played(page, live_collection):
    live = live_collection()
    live.module.tick()
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-col-state", "idle")
    expect(f.locator(".col-total")).to_have_text("5 records · 14 plays")
    recent = f.locator('.col-list[data-list="recent"] .col-row')
    expect(recent).to_have_count(3)
    expect(recent.nth(0).locator(".col-row-album")).to_have_text("Other People")
    expect(recent.nth(0).locator(".col-row-artist")).to_have_text("Someone Else")
    expect(recent.nth(0).locator(".col-row-figure")).to_have_text("Dec 1, 2026")
    expect(f.locator('.col-list[data-list="most"]')).to_be_hidden()          # the card has room for one list
    requests.post(live.url + "/api/control/show", json={"instance_id": "collection"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    most = f.locator('.col-list[data-list="most"] .col-row')
    expect(most.nth(0).locator(".col-row-album")).to_have_text("Other People")
    expect(most.nth(0).locator(".col-row-figure")).to_have_text("9 plays")
    expect(most.nth(2).locator(".col-row-figure")).to_have_text("1 play")


def test_a_matched_song_shows_its_record_and_the_play_count_moves_when_the_play_counts(page, live_collection):
    live = live_collection()
    live.module.tick()
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-col-state", "idle")
    started = time.time()
    live.module.clock = lambda: started
    live.play("Opening Number", album="First Album")
    expect(f.locator("html")).to_have_attribute("data-col-state", "playing", timeout=3000)   # pushed, not polled
    expect(f.locator(".col-album")).to_have_text("First Album")
    expect(f.locator(".col-artist")).to_have_text("The Examples")
    expect(f.locator(".col-track")).to_have_text("A1 · Opening Number")
    expect(f.locator(".col-plays")).to_have_text("Played 4 times")
    expect(f.locator(".col-last")).to_have_text("Last played Nov 20, 2026")
    expect(f.locator(".col-cover-img")).to_be_visible()
    expect(f.locator(".col-cover-img")).to_have_attribute("src", "https://codahosted.io/docs/x/blobs/cover.jpg")
    live.module.clock = lambda: started + 200
    live.play("Second Song", album="First Album")
    live.module.clock = lambda: started + 260
    live.module.tick()
    expect(f.locator(".col-plays")).to_have_text("Play 5", timeout=3000)
    expect(f.locator(".col-track")).to_have_text("A2 · Second Song")
    expect(f.locator(".col-last")).to_have_text("Last played Nov 20, 2026")
    assert [song["New Play"] for song in live.coda.logged] == [False, True]


def test_a_record_never_played_before_says_so_and_names_are_drawn_as_text(page, live_collection):
    live = live_collection()
    live.coda.rows[1]["values"]["Album"] = "<b>Live</b> At The Hall"
    live.coda.rows[1]["values"]["Cover"] = ""
    live.module.tick()
    page.goto(live.url)
    f = frame(page)
    live.play("Crowd Noise")
    expect(f.locator(".col-album")).to_have_text("<b>Live</b> At The Hall", timeout=3000)
    expect(f.locator(".col-plays")).to_have_text("First play")
    expect(f.locator(".col-last")).to_have_text("")
    expect(f.locator(".col-cover-img")).to_be_hidden()


def test_a_song_on_no_record_leaves_the_lists_showing(page, live_collection):
    live = live_collection()
    live.module.tick()
    page.goto(live.url)
    live.play("Never Owned This", artist="Radio Band")
    page.wait_for_timeout(600)
    expect(frame(page).locator("html")).to_have_attribute("data-col-state", "idle")


def test_messages_for_no_settings_no_plays_and_no_coda(page, live_collection):
    live = live_collection({"doc": DOC})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-col-state", "setup")
    expect(f.locator(".col-empty")).to_have_text("Add your Coda API token and doc in Settings")


def test_a_collection_with_no_plays_yet_says_so(page, live_collection):
    live = live_collection()
    for row in live.coda.rows:
        row["values"].update({"Plays": 0, "Last Played": ""})
    live.module.tick()
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-col-state", "empty")
    expect(f.locator(".col-total")).to_have_text("5 records · 0 plays")
    expect(f.locator(".col-empty")).to_have_text("No plays logged yet")


def test_coda_out_of_reach_says_so(page, live_collection):
    live = live_collection()
    live.coda.fail = OSError("no route")
    live.module.tick()
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-col-state", "error")
    expect(f.locator(".col-empty")).to_have_text("Coda is unavailable")
