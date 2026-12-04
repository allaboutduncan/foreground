"""The muted record both music widgets draw: it spins while something plays, with the cover as its label."""
import json
import time

from playwright.sync_api import expect

from tests.e2e.test_collection import frame as collection_frame, live_collection  # noqa: F401  (fixture)
from tests.e2e.test_now_playing_lyrics import frame as np_frame, live_lyrics  # noqa: F401  (fixture)


def spin(locator):
    return locator.evaluate("node => getComputedStyle(node).animationName")


def test_the_record_spins_with_the_cover_as_its_label_and_the_playing_groove_lit(page, live_collection):
    live = live_collection()
    live.module.tick()
    page.goto(live.url)
    f = collection_frame(page)
    started = time.time()
    live.module.clock = lambda: started
    live.play("Opening Number", album="First Album")
    expect(f.locator("html")).to_have_attribute("data-col-state", "playing", timeout=3000)
    record = f.locator(".col-now .col-cover .col-record")
    expect(record).to_be_visible()
    assert spin(record) == "col-spin"
    expect(record.locator(".col-cover-img")).to_be_visible()                  # the cover is the label
    grooves = record.locator(".col-groove")
    expect(grooves).to_have_count(2)                                           # side A of First Album has two tracks
    expect(grooves.nth(0)).to_have_attribute("data-state", "current")
    expect(grooves.nth(1)).to_have_attribute("data-state", "other")
    live.module.clock = lambda: started + 200
    live.play("Second Song", album="First Album")
    expect(grooves.nth(1)).to_have_attribute("data-state", "current", timeout=3000)
    expect(grooves.nth(0)).to_have_attribute("data-state", "other")


def test_with_nothing_playing_the_record_rests_with_the_collection_size_on_its_label(page, live_collection):
    live = live_collection()
    live.module.tick()
    page.goto(live.url)
    f = collection_frame(page)
    expect(f.locator("html")).to_have_attribute("data-col-state", "idle")
    record = f.locator(".col-idle .col-record")
    expect(record).to_be_visible()
    assert spin(record) == "none"
    expect(f.locator(".col-record-count")).to_have_text("5")
    expect(f.locator(".col-record-unit")).to_have_text("records")
    expect(f.locator(".col-idle .col-arm")).to_have_attribute("data-arm", "parked")


def test_a_record_without_a_cover_still_spins_with_a_plain_label(page, live_collection):
    live = live_collection()
    live.coda.rows[1]["values"]["Cover"] = ""
    live.module.tick()
    page.goto(live.url)
    f = collection_frame(page)
    live.play("Crowd Noise")
    expect(f.locator("html")).to_have_attribute("data-col-state", "playing", timeout=3000)
    expect(f.locator(".col-cover-img")).to_be_hidden()
    expect(f.locator(".col-cover-none")).to_be_visible()
    assert spin(f.locator(".col-now .col-record")) == "col-spin"
    expect(f.locator(".col-now .col-groove").nth(1)).to_have_attribute("data-state", "current")


def test_now_playing_shows_the_record_by_default_and_spins_it_on_the_card(page, live_lyrics):
    live = live_lyrics("false")
    page.goto(live.url)
    f = np_frame(page)
    expect(f.locator(".np-record")).to_be_visible()                            # before anything has played
    expect(f.locator("html")).to_have_attribute("data-np-spin", "off")
    assert spin(f.locator(".np-record")) == "none"
    live.post("track", {"title": "Dreams", "artist": "Fleetwood Mac", "art_url": "https://art.example/cover.png"})
    expect(f.locator("html")).to_have_attribute("data-np-spin", "on", timeout=3000)
    expect(f.locator("html")).to_have_attribute("data-view", "card")
    assert spin(f.locator(".np-record")) == "np-spin"
    art = f.locator(".np-record .np-art")                                     # the art is the record's label
    expect(art).to_have_attribute("src", "https://art.example/cover.png")


def test_now_playing_rests_the_record_when_the_last_play_is_old(page, live_lyrics):
    live = live_lyrics("false")
    old = {"track": {"title": "Dreams", "artist": "Fleetwood Mac", "album": None, "art_url": None, "played_at": time.time() - 3600},
           "confirmed": True, "history": []}
    old["history"] = [old["track"]]
    page.route("**/api/widgets/now-playing/now?*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(old)))
    page.goto(live.url)
    f = np_frame(page)
    expect(f.locator(".np-title")).to_have_text("Dreams")
    expect(f.locator("html")).to_have_attribute("data-np-spin", "off")
    page.unroute("**/api/widgets/now-playing/now?*")
    live.post("audio", {"matched": True})                                      # sound again: it turns
    expect(f.locator("html")).to_have_attribute("data-np-spin", "on", timeout=3000)


def test_a_sound_with_no_track_shown_does_not_start_the_record(page, live_lyrics):
    live = live_lyrics("false")
    page.goto(live.url)
    f = np_frame(page)
    expect(f.locator(".np-record")).to_be_visible()
    live.post("audio", {"matched": False})
    page.wait_for_timeout(500)
    expect(f.locator("html")).to_have_attribute("data-np-spin", "off")
