"""The muted record both music widgets draw: it spins while something plays, with the cover as its label."""
import json
import time

import requests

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


NARROW = ("widgets:\n  - {id: now-playing, col: 1, row: 1}\n"
          "  - {id: collection, col: 2, row: 1, settings: %s}\n"
          "  - {id: clock, col: 3, row: 1}\n  - {id: clock, col: 4, row: 1}\n")


def roundness(locator):
    box = locator.bounding_box()
    return box["width"] / box["height"]


def test_the_record_stays_round_on_a_card_one_column_wide(page, make_live):
    import sys
    from foreground import PACKAGE_DIR
    from tests.test_widget_collection import DOC, Coda
    live = make_live(config_text=NARROW % json.dumps({"api_token": "t0ken", "doc": DOC}), widget_dirs=[PACKAGE_DIR / "widgets"])
    module = sys.modules["foreground_widget_collection"]
    module.opener = Coda()
    module.spawn = lambda work: work()
    module.tick()
    page.set_viewport_size({"width": 1600, "height": 900})
    page.goto(live.url)
    f = collection_frame(page)
    expect(f.locator("html")).to_have_attribute("data-col-state", "idle")
    assert abs(roundness(f.locator(".col-idle .col-record")) - 1) < 0.02
    requests.post(f"{live.url}/api/events/now-playing", json={"event": "track", "data": {"title": "Opening Number", "artist": "The Examples", "album": "First Album"}},
                  headers={"Authorization": "Bearer secret"}, timeout=5).raise_for_status()
    requests.post(f"{live.url}/api/control/dismiss", json={"instance_id": "now-playing"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-col-state", "playing", timeout=3000)
    assert abs(roundness(f.locator(".col-now .col-record")) - 1) < 0.02
    assert abs(roundness(np_frame(page).locator(".np-record")) - 1) < 0.02


IMAGE = "widgets:\n  - {id: clock, col: 1, row: 1}\n  - {id: now-playing, col: 2, row: 1, settings: {record_image: %s}}\n"


def image_live(page, make_live, choice, art=True):
    import sys
    from foreground import PACKAGE_DIR
    from tests.e2e.test_collection import PNG
    live = make_live(config_text=IMAGE % choice, widget_dirs=[PACKAGE_DIR / "widgets"])
    sys.modules["foreground_widget_now_playing"].spawn = lambda work: None
    page.route("https://art.example/**", lambda route: route.fulfill(status=200, content_type="image/png", body=PNG))
    page.goto(live.url)
    f = np_frame(page)
    expect(f.locator(".np-record")).to_be_visible()
    data = {"title": "Dreams", "artist": "Fleetwood Mac"}
    if art:
        data["art_url"] = "https://art.example/cover.png"
    requests.post(f"{live.url}/api/events/now-playing", json={"event": "track", "data": data},
                  headers={"Authorization": "Bearer secret"}, timeout=5).raise_for_status()
    expect(f.locator(".np-title")).to_have_text("Dreams", timeout=3000)
    return live, f


def page_of(f):
    return f.owner.page


def show(live, f):
    requests.post(live.url + "/api/control/show", json={"instance_id": "now-playing"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    page_of(f).wait_for_timeout(1500)                                   # let the card finish growing


def test_the_spinning_record_is_the_default_image(page, make_live):
    live, f = image_live(page, make_live, "spinning")
    show(live, f)
    expect(f.locator("html")).to_have_attribute("data-np-image", "spinning")
    expect(f.locator(".np-sleeve")).to_be_hidden()
    expect(f.locator(".np-record .np-art")).to_be_visible()


def test_cover_shows_the_album_art_over_the_whole_box_when_fullscreen(page, make_live):
    live, f = image_live(page, make_live, "cover")
    expect(f.locator(".np-sleeve")).to_be_hidden()                       # the card keeps the record
    show(live, f)
    expect(f.locator("html")).to_have_attribute("data-np-image", "cover")
    sleeve, box = f.locator(".np-sleeve"), f.locator(".np-cover")
    expect(sleeve).to_be_visible()
    expect(f.locator(".np-sleeve-img")).to_have_attribute("src", "https://art.example/cover.png")
    a, b = sleeve.bounding_box(), box.bounding_box()
    assert abs(a["width"] - b["width"]) < 2 and abs(a["height"] - b["height"]) < 2


def test_cover_without_art_falls_back_to_the_record(page, make_live):
    live, f = image_live(page, make_live, "cover", art=False)
    show(live, f)
    expect(f.locator(".np-sleeve")).to_be_hidden()
    expect(f.locator(".np-record")).to_be_visible()


def test_combo_slides_the_record_out_of_the_right_side_of_the_sleeve(page, make_live):
    live, f = image_live(page, make_live, "combo")
    show(live, f)
    expect(f.locator("html")).to_have_attribute("data-np-image", "combo")
    sleeve, record = f.locator(".np-sleeve"), f.locator(".np-record")
    expect(sleeve).to_be_visible()
    s, r = sleeve.bounding_box(), record.bounding_box()
    assert r["x"] > s["x"] and r["x"] + r["width"] > s["x"] + s["width"] + 10   # sticks out on the right
    assert abs(r["width"] - r["height"]) < 2
    assert spin(record) == "np-spin"


def test_combo_without_art_keeps_a_plain_sleeve(page, make_live):
    live, f = image_live(page, make_live, "combo", art=False)
    show(live, f)
    expect(f.locator(".np-sleeve")).to_be_visible()
    expect(f.locator(".np-sleeve-img")).to_be_hidden()
