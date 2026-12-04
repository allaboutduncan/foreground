"""Long titles: credits move to their own line, and what is left shrinks to fit two lines."""
import pytest
import requests
from playwright.sync_api import expect

from tests.e2e.test_now_playing_lyrics import frame, live_lyrics  # noqa: F401  (fixture)

LONG = "...Everything Else Is Just The Weather (feat. Anthe)"


def post_track(live, title):
    live.post("track", {"title": title, "artist": "Psychonaut", "album": "World Maker"})


@pytest.mark.parametrize("title,main,credit", [
    (LONG, "...Everything Else Is Just The Weather", "feat. Anthe"),
    ("Go Your Own Way - 2004 Remaster", "Go Your Own Way", "2004 Remaster"),
    ("Song For Later [feat. Somebody] (Live)", "Song For Later", "feat. Somebody · Live"),
    ("Get Lucky (Radio Edit)", "Get Lucky", "Radio Edit"),
    ("Hey Ya! - Remastered 2011", "Hey Ya!", "Remastered 2011"),
    ("Watermelon Man (ft. Someone Else)", "Watermelon Man", "ft. Someone Else"),
    ("(Don't Fear) The Reaper", "(Don't Fear) The Reaper", ""),
    ("Song (Part 2)", "Song (Part 2)", ""),
    ("Live Forever", "Live Forever", ""),
    ("(Live)", "(Live)", ""),
])
def test_credits_move_off_the_title_onto_their_own_line(page, live_lyrics, title, main, credit):
    live = live_lyrics("false")
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".np-record")).to_be_visible()
    post_track(live, title)
    expect(f.locator(".np-title")).to_have_text(main, timeout=3000)
    if credit:
        expect(f.locator(".np-credit")).to_have_text(credit)
        expect(f.locator(".np-credit")).to_be_visible()
    else:
        expect(f.locator(".np-credit")).to_be_hidden()


def lines(locator):
    return locator.evaluate("n => { const s = getComputedStyle(n); return n.getBoundingClientRect().height / parseFloat(s.lineHeight); }")


def size(locator):
    return locator.evaluate("n => parseFloat(getComputedStyle(n).fontSize)")


@pytest.mark.parametrize("lyrics", ["true", "false"])
def test_a_long_title_shrinks_to_two_lines_on_the_card_and_fullscreen(page, live_lyrics, lyrics):
    live = live_lyrics(lyrics)
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(live.url)
    f = frame(page)
    title = f.locator(".np-title")
    post_track(live, "Short")
    expect(title).to_have_text("Short", timeout=3000)
    page.wait_for_timeout(300)
    card_full = size(title)
    post_track(live, LONG.replace(" (feat. Anthe)", " Of The World And Then Some More"))
    expect(title).to_contain_text("Then Some More", timeout=3000)
    page.wait_for_timeout(300)
    assert lines(title) <= 2.2
    assert size(title) < card_full
    requests.post(live.url + "/api/control/show", json={"instance_id": "now-playing"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    page.wait_for_timeout(1500)
    assert lines(title) <= 2.2
    post_track(live, "Short")
    expect(title).to_have_text("Short", timeout=3000)
    page.wait_for_timeout(300)
    assert lines(title) <= 1.2
    assert size(title) > 40                                                       # a short title keeps its size
