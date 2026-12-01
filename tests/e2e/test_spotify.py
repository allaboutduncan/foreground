import base64
import json
import re
import sys

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR
from tests.test_widget_spotify import LOOPBACK, Spotify, episode, now_playing, played, track

CONFIG = """
widgets:
  - {id: spotify, col: 1, row: 1, settings: {client_id: cid, client_secret: s3cret, recent_count: 3, carousel_seconds: 2}}
  - {id: spotify, col: 2, row: 1, settings: {client_id: cid, client_secret: s3cret, account: dara}}
  - {id: spotify, col: 3, row: 1}
"""
ART = "https://i.scdn.co/image/big"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
CONNECT = "/api/widgets/spotify/connect?instance="


@pytest.fixture
def make_sp(make_live, page, tmp_path):
    def make(config_text=CONFIG):
        # The first placement is signed in before the app starts; "dara" is not.
        folder = tmp_path / "live-0" / "data" / "spotify"
        folder.mkdir(parents=True)
        (folder / "tokens.json").write_text(json.dumps({"cid|": {"refresh_token": "refresh-token-0", "name": "Phillip"}}))
        live = make_live(config_text=config_text, widget_dirs=[PACKAGE_DIR / "widgets"])
        live.module = sys.modules["foreground_widget_spotify"]
        live.sp = live.module.opener = Spotify()
        page.route("https://i.scdn.co/**", lambda route: route.fulfill(status=200, content_type="image/png", body=PNG))

        def play(playing, recent=()):
            live.sp.playing, live.sp.recent = playing, list(recent)
            live.module.poll(force=True)

        live.play = play
        return live

    return make


@pytest.fixture
def live_sp(make_sp):
    return make_sp()


def frame(page, instance="spotify"):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def test_playing_item_shows_details_art_and_progress(page, live_sp):
    live_sp.play(now_playing(track(), position=60))
    page.goto(live_sp.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-sp-state", "playing")
    expect(f.locator(".sp-label-text")).to_have_text("Now playing")
    expect(f.locator(".sp-title")).to_have_text("Pelota")
    expect(f.locator(".sp-artist")).to_have_text("Khruangbin")
    expect(f.locator(".sp-album")).to_have_text("Mordechai")
    expect(f.locator(".sp-art-img")).to_be_visible()
    expect(f.locator(".sp-art-img")).to_have_attribute("src", ART)
    expect(f.locator(".sp-bg-layer[data-on='true']")).to_have_css("background-image", re.compile(re.escape("i.scdn.co/image/big")))
    expect(f.locator(".sp-progress")).to_have_attribute("data-progress", "known")
    expect(f.locator(".sp-elapsed")).to_have_text(re.compile(r"^1:0\d$"))
    expect(f.locator(".sp-duration")).to_have_text("3:20")
    expect(f.locator(".sp-eq")).to_be_visible()


def test_pausing_stops_the_clock_and_a_new_item_appears_without_reloading(page, live_sp):
    live_sp.play(now_playing(track(), position=60))
    page.goto(live_sp.url)
    f = frame(page)
    expect(f.locator(".sp-title")).to_have_text("Pelota")
    f.locator("html").evaluate("e => { e.dataset.kept = 'yes' }")
    live_sp.play(now_playing(track(), position=95, playing=False))
    expect(f.locator("html")).to_have_attribute("data-sp-state", "paused", timeout=3000)
    expect(f.locator(".sp-label-text")).to_have_text("Paused")
    expect(f.locator(".sp-elapsed")).to_have_text("1:35")
    expect(f.locator(".sp-eq")).to_be_hidden()
    page.wait_for_timeout(2200)
    expect(f.locator(".sp-elapsed")).to_have_text("1:35")
    live_sp.play(now_playing(episode(name="<b>Ep</b>", images=[], show={"name": "Song Exploder", "images": []}), position=70))
    expect(f.locator(".sp-title")).to_have_text("<b>Ep</b>", timeout=3000)  # drawn as text
    expect(f.locator(".sp-artist")).to_have_text("Song Exploder")
    expect(f.locator(".sp-art-img")).to_be_hidden()
    expect(f.locator(".sp-duration")).to_have_text("30:00")
    expect(f.locator("html")).to_have_attribute("data-kept", "yes")


def test_with_nothing_playing_recent_tracks_take_turns(page, live_sp):
    live_sp.play(None, [played(track("One"), "2026-11-01T00:00:00Z"), played(track("Two"), "2026-10-01T00:00:00Z")])
    page.goto(live_sp.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-sp-state", "recent")
    expect(f.locator(".sp-title")).to_have_text("One")
    expect(f.locator(".sp-label-text")).to_have_text(re.compile(r"^Played \d+ days ago$"))
    expect(f.locator(".sp-progress")).to_be_hidden()
    expect(f.locator(".sp-dot")).to_have_count(2)
    expect(f.locator(".sp-title")).to_have_text("Two", timeout=4000)
    expect(f.locator(".sp-title")).to_have_text("One", timeout=4000)


def test_fullscreen_keeps_the_same_frame(page, live_sp):
    live_sp.play(now_playing(track()))
    page.goto(live_sp.url)
    f = frame(page)
    expect(f.locator(".sp-title")).to_have_text("Pelota")
    f.locator("html").evaluate("e => { e.dataset.kept = 'yes' }")
    requests.post(live_sp.url + "/api/control/show", json={"instance_id": "spotify"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    expect(f.locator("html")).to_have_attribute("data-kept", "yes")
    expect(f.locator(".sp-title")).to_be_visible()


def test_messages_for_nothing_playing_not_connected_and_no_settings(page, live_sp):
    live_sp.play(None)
    page.goto(live_sp.url)
    expect(frame(page).locator("html")).to_have_attribute("data-sp-state", "idle")
    expect(frame(page).locator(".sp-empty")).to_have_text("Nothing playing")
    expect(frame(page, "spotify-2").locator("html")).to_have_attribute("data-sp-state", "connect")
    expect(frame(page, "spotify-2").locator(".sp-empty")).to_have_text("Connect to Spotify in Settings")
    expect(frame(page, "spotify-3").locator("html")).to_have_attribute("data-sp-state", "setup")
    expect(frame(page, "spotify-3").locator(".sp-empty")).to_have_text("Add your Spotify client ID and secret in Settings")


def test_spotify_out_of_reach_says_so(page, live_sp):
    live_sp.sp.fail = True
    live_sp.module.poll(force=True)
    page.goto(live_sp.url)
    expect(frame(page).locator("html")).to_have_attribute("data-sp-state", "error")
    expect(frame(page).locator(".sp-empty")).to_have_text("Spotify is unavailable")


# ---- the settings page and the connect page ----

def test_the_settings_page_links_each_placement_to_its_connect_page(page, live_sp):
    page.goto(live_sp.url + "/settings")
    rows = page.locator('.fg-settings-item[data-widget="spotify"]')
    expect(rows).to_have_count(3)
    rows.nth(1).click()
    link = page.locator('.fg-settings-card[data-widget="spotify"] a.fg-settings-setup')
    expect(link).to_have_count(1)
    expect(link).to_have_text("Connect to Spotify")
    expect(link).to_have_attribute("href", CONNECT + "spotify-2")


def test_connecting_by_pasting_the_address_back(page, context, live_sp):
    context.route("https://accounts.spotify.com/**", lambda route: route.fulfill(status=200, content_type="text/html", body="<p>consent</p>"))
    page.goto(live_sp.url + CONNECT + "spotify-2")
    expect(page.locator("html")).to_have_attribute("data-sp-connect", "paste")
    expect(page.locator(".sp-connect-redirect")).to_have_text(LOOPBACK)
    expect(page.locator(".sp-connect-status")).to_have_text("Not connected")
    expect(page.locator(".sp-connect-paste")).to_be_visible()
    with context.expect_page() as opened:
        page.locator(".sp-connect-link").click()
    consent = opened.value
    consent.wait_for_url(re.compile(r"^https://accounts\.spotify\.com/authorize\?"))
    state = re.search(r"[?&]state=([^&]+)", consent.url).group(1)
    assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A8080%2Fapi%2Fwidgets%2Fspotify%2Fcallback" in consent.url
    page.locator(".sp-connect-paste").fill("nonsense")
    page.locator(".sp-connect-finish").click()
    expect(page.locator(".sp-connect-message")).to_contain_text("no sign-in code")
    live_sp.sp.name = "Dara"
    page.locator(".sp-connect-paste").fill(f"{LOOPBACK}?code=good-code&state={state}")
    page.locator(".sp-connect-finish").click()
    expect(page.locator(".sp-connect-status")).to_have_text("Connected as Dara")
    expect(page.locator(".sp-connect-message")).to_have_text("")
    expect(page.locator(".sp-connect-paste")).to_have_value("")
    assert not any(secret in page.content() for secret in ("s3cret", "access-token-", "refresh-token-"))


def test_the_connect_page_of_a_signed_in_placement_says_who(page, live_sp):
    page.goto(live_sp.url + CONNECT + "spotify&result=ok")
    expect(page.locator(".sp-connect-status")).to_have_text("Connected as Phillip")
    expect(page.locator(".sp-connect-link")).to_be_visible()  # connecting again is allowed


@pytest.mark.parametrize("result,text", [("denied", "did not grant"), ("expired", "expired"), ("refused", "refused"), ("failed", "could not")])
def test_a_sign_in_that_came_back_without_working_is_explained(page, live_sp, result, text):
    page.goto(live_sp.url + CONNECT + "spotify-2&result=" + result)
    expect(page.locator(".sp-connect-message")).to_contain_text(text)
    expect(page.locator(".sp-connect-status")).to_have_text("Not connected")


def test_without_a_client_id_and_secret_the_connect_page_points_to_settings(page, live_sp):
    page.goto(live_sp.url + CONNECT + "spotify-3")
    expect(page.locator(".sp-connect-status")).to_contain_text("client ID and secret in Settings")
    expect(page.locator(".sp-connect-link")).to_be_hidden()
    expect(page.locator(".sp-connect-paste")).to_be_hidden()


def test_over_https_the_connect_page_names_its_own_callback_and_needs_no_pasting(page, live_sp):
    page.goto(live_sp.url + CONNECT + "spotify-2")
    expect(page.locator("html")).to_have_attribute("data-sp-connect", "paste")
    assert page.evaluate("SpotifyConnect.redirectFor('https:', 'https://fg.example.com')") == "https://fg.example.com/api/widgets/spotify/callback"
    assert page.evaluate("SpotifyConnect.redirectFor('http:', 'http://192.168.1.5:8080')") == LOOPBACK
    page.evaluate("SpotifyConnect.show('https:', 'https://fg.example.com')")
    expect(page.locator("html")).to_have_attribute("data-sp-connect", "direct")
    expect(page.locator(".sp-connect-redirect")).to_have_text("https://fg.example.com/api/widgets/spotify/callback")
    expect(page.locator(".sp-connect-paste")).to_be_hidden()


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_the_connect_page_wears_the_chosen_theme(page, make_sp, theme):
    live = make_sp(f"theme: {theme}\nappearance: light\n" + CONFIG)
    page.goto(live.url + "/settings")
    expect(page.locator("html")).to_have_attribute("data-style", theme)
    wanted = page.locator("body").evaluate("e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).color, getComputedStyle(e).fontFamily]")
    page.goto(live.url + CONNECT + "spotify")
    expect(page.locator("html")).to_have_attribute("data-style", theme)
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.locator("body")).to_have_css("background-color", wanted[0])
    expect(page.locator("body")).to_have_css("color", wanted[1])


def test_an_account_spotify_will_not_serve_is_named_on_the_card(page, live_sp):
    live_sp.sp.status = 403
    live_sp.module.poll(force=True)
    page.goto(live_sp.url)
    expect(frame(page).locator("html")).to_have_attribute("data-sp-state", "error")
    expect(frame(page).locator(".sp-empty")).to_have_text("Spotify will not serve this account. Check the user list of your Spotify app")
