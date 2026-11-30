import requests
from playwright.sync_api import expect

GOOD = '.fg-card[data-instance="good-backend"]'
SCHEDULED = '.fg-card[data-instance="scheduled"]'


def token(locator, name):
    return locator.evaluate("(el, n) => getComputedStyle(el).getPropertyValue(n).trim()", name)


def test_pages_and_widgets_use_the_chosen_theme(page, live_instrument):
    page.goto(live_instrument.url)
    expect(page.locator("html")).to_have_attribute("data-style", "instrument")
    assert token(page.locator("html"), "--fg-radius") == "4px"
    frame = page.frame_locator(GOOD + " iframe")
    expect(frame.locator("#view")).to_have_text("card")
    html = frame.locator("html")
    expect(html).to_have_attribute("data-style", "instrument")
    expect(frame.locator('link[href="/static/themes/instrument.css"]')).to_have_count(1)
    page.wait_for_function(
        "sel => getComputedStyle(document.querySelector(sel).contentDocument.documentElement)"
        ".getPropertyValue('--fg-accent').trim().toUpperCase() === '#C6F24E'",
        arg=GOOD + " iframe",
    )


def test_default_theme_is_dusk(page, live):
    page.goto(live.url)
    expect(page.locator("html")).to_have_attribute("data-style", "dusk")
    assert token(page.locator("html"), "--fg-radius") == "28px"


def test_custom_css_still_wins_over_a_theme(page, live_marquee_custom):
    page.goto(live_marquee_custom.url)
    assert token(page.locator("html"), "--fg-accent") == "rgb(1, 2, 3)"
    assert token(page.locator("html"), "--fg-radius") == "0px"  # the rest of the theme still applies
    frame = page.frame_locator(GOOD + " iframe")
    expect(frame.locator("#view")).to_have_text("card")
    page.wait_for_function(
        "sel => getComputedStyle(document.querySelector(sel).contentDocument.documentElement)"
        ".getPropertyValue('--fg-accent').trim() === 'rgb(1, 2, 3)'",
        arg=GOOD + " iframe",
    )


def test_bundled_theme_fonts_load(page, live_instrument):
    page.goto(live_instrument.url)
    expect(page.locator(GOOD + " .fg-card-name")).to_be_visible()
    page.wait_for_function(
        "() => document.fonts.ready.then(() => Array.from(document.fonts)"
        ".some(f => f.family.replace(/\"/g, '') === 'IBM Plex Mono' && f.status === 'loaded'))"
    )


def test_instrument_shows_a_header_strip_with_name_and_grid_cell(page, live_instrument):
    page.goto(live_instrument.url)
    expect(page.locator(GOOD + " .fg-card-name")).to_have_text("Good Backend")
    expect(page.locator(GOOD + " .fg-card-cell")).to_have_text("1,1")
    expect(page.locator(SCHEDULED + " .fg-card-cell")).to_have_text("2,1 · 2×1")
    expect(page.locator(GOOD + " .fg-card-header")).to_be_visible()
    expect(page.locator(GOOD + " .fg-card-priority")).to_be_hidden()


def test_instrument_header_shows_priority_when_fullscreen(page, live_instrument):
    page.goto(live_instrument.url)
    expect(page.frame_locator(GOOD + " iframe").locator("#view")).to_have_text("card")
    live_instrument.post_event("good-backend", "ping", {"n": 1})
    expect(page.locator(GOOD)).to_have_attribute("data-state", "fullscreen")
    expect(page.locator(GOOD + " .fg-card-priority")).to_have_text("Priority 5")
    expect(page.locator(GOOD + " .fg-card-priority")).to_be_visible()
    expect(page.locator(GOOD + " .fg-card-cell")).to_be_hidden()


def test_other_themes_hide_the_header_strip(page, live):
    page.goto(live.url)
    expect(page.locator(GOOD + " .fg-card-header")).to_be_hidden()
    expect(page.frame_locator(GOOD + " iframe").locator("#view")).to_have_text("card")


def test_widget_iframe_still_fills_the_card_below_the_header(page, live_instrument):
    page.goto(live_instrument.url)
    expect(page.frame_locator(GOOD + " iframe").locator("#view")).to_have_text("card")
    card = page.locator(GOOD).bounding_box()
    header = page.locator(GOOD + " .fg-card-header").bounding_box()
    frame = page.locator(GOOD + " iframe").bounding_box()
    assert abs((header["height"] + frame["height"]) - card["height"]) < 4
    assert frame["height"] > 50


# -- the settings page -------------------------------------------------------


def test_settings_page_offers_three_themes_and_three_appearances(page, live):
    page.goto(live.url + "/settings")
    expect(page.locator(".fg-theme-option")).to_have_count(3)
    expect(page.locator('.fg-theme-option[data-theme="dusk"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator('.fg-theme-option[data-theme="dusk"] .fg-theme-inuse')).to_have_text("In use")
    expect(page.locator(".fg-segment-btn")).to_have_text(["Dark", "Light", "Auto"])
    expect(page.locator('.fg-segment-btn[data-appearance="dark"]')).to_have_attribute("aria-pressed", "true")


def test_picking_a_theme_previews_it_and_save_applies_it(page, live):
    page.goto(live.url + "/settings")
    page.locator('.fg-theme-option[data-theme="marquee"]').click()
    expect(page.locator("html")).to_have_attribute("data-style", "marquee")  # previewed on this page
    expect(page.locator("#fg-theme-link")).to_have_attribute("href", "/static/themes/marquee.css")
    expect(page.locator(".fg-look-note")).to_contain_text("Save")
    assert requests.get(live.url + "/api/state", timeout=5).json()["theme"] == "dusk"  # not applied yet

    page.locator('.fg-segment-btn[data-appearance="light"]').click()
    expect(page.locator("html")).to_have_attribute("data-theme", "light")

    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_contain_text("Saved")
    state = requests.get(live.url + "/api/state", timeout=5).json()
    assert (state["theme"], state["appearance"]) == ("marquee", "light")
    expect(page.locator('.fg-theme-option[data-theme="marquee"] .fg-theme-inuse')).to_have_text("In use")

    page.reload()
    expect(page.locator('.fg-theme-option[data-theme="marquee"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator('.fg-segment-btn[data-appearance="light"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("html")).to_have_attribute("data-style", "marquee")


def test_open_display_switches_theme_when_one_is_saved(page, live):
    page.goto(live.url)
    expect(page.locator("html")).to_have_attribute("data-style", "dusk")
    page.wait_for_function("() => window.fgStreamOpen === true")
    view = requests.get(live.url + "/api/settings", timeout=5).json()
    body = {"theme": "instrument", "appearance": "dark", "grid": view["grid"], "widgets": view["entries"]}
    assert requests.put(live.url + "/api/settings", json=body, timeout=5).status_code == 200
    expect(page.locator("html")).to_have_attribute("data-style", "instrument", timeout=15000)
    expect(page.frame_locator(GOOD + " iframe").locator("html")).to_have_attribute("data-style", "instrument")
