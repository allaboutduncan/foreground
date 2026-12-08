import requests
from playwright.sync_api import expect

GOOD = '.fg-card[data-instance="good-backend"]'
SCHEDULED = '.fg-card[data-instance="scheduled"]'


def test_grid_has_one_card_per_placed_instance(page, live):
    page.goto(live.url)
    expect(page.locator(".fg-grid > .fg-card")).to_have_count(2)
    expect(page.locator(GOOD)).to_have_attribute("data-state", "card")
    expect(page.locator(GOOD)).to_have_attribute("data-widget", "good-backend")


def test_cards_sit_in_their_configured_cells(page, live):
    page.goto(live.url)
    expect(page.locator(".fg-grid > .fg-card")).to_have_count(2)
    a, b = page.locator(GOOD).bounding_box(), page.locator(SCHEDULED).bounding_box()
    assert abs(a["y"] - b["y"]) < 1 and b["x"] > a["x"] + a["width"] - 1  # same row, next column


def test_page_theme_follows_config(page, live, live_light_custom):
    page.goto(live.url)
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.goto(live_light_custom.url)
    expect(page.locator("html")).to_have_attribute("data-theme", "light")


def test_event_makes_card_fullscreen_hides_others_then_dismiss_restores(page, live):
    page.goto(live.url)
    frame = page.frame_locator(GOOD + " iframe")
    expect(frame.locator("#view")).to_have_text("card")  # page and stream are up
    live.post_event("good-backend", "ping", {"n": 1})
    expect(page.locator(GOOD)).to_have_attribute("data-state", "fullscreen")
    expect(page.locator(SCHEDULED)).to_have_attribute("data-state", "hidden")
    page.wait_for_function(
        "sel => { const r = document.querySelector(sel).getBoundingClientRect();"
        " return r.width >= window.innerWidth - 1 && r.height >= window.innerHeight - 1; }",
        arg=GOOD,
    )
    requests.post(live.url + "/api/control/dismiss", timeout=5)
    expect(page.locator(GOOD)).to_have_attribute("data-state", "card")
    expect(page.locator(SCHEDULED)).to_have_attribute("data-state", "card")


def test_widget_receives_its_events_and_view_changes(page, live):
    page.goto(live.url)
    frame = page.frame_locator(GOOD + " iframe")
    expect(frame.locator("#view")).to_have_text("card")
    live.post_event("good-backend", "ping", {"n": 7})
    expect(frame.locator("#out")).to_have_text("7")
    expect(frame.locator("#view")).to_have_text("fullscreen")
    expect(frame.locator("html")).to_have_attribute("data-view", "fullscreen")


def test_iframe_is_not_reloaded_when_going_fullscreen(page, live):
    page.goto(live.url)
    frame = page.frame_locator(GOOD + " iframe")
    expect(frame.locator("#view")).to_have_text("card")
    frame.locator("html").evaluate("el => el.dataset.marker = 'kept'")
    live.post_event("good-backend", "ping", {"n": 1})
    expect(frame.locator("#view")).to_have_text("fullscreen")
    assert frame.locator("html").get_attribute("data-marker") == "kept"


def test_theme_and_custom_css_reach_inside_widgets(page, live_light_custom):
    page.goto(live_light_custom.url)
    frame = page.frame_locator(GOOD + " iframe")
    expect(frame.locator("#view")).to_have_text("card")
    html = frame.locator("html")
    expect(html).to_have_attribute("data-theme", "light")
    expect(html).to_have_attribute("data-widget", "good-backend")
    page.wait_for_function(
        "() => getComputedStyle(document.querySelector('.fg-card iframe').contentDocument.documentElement)"
        ".getPropertyValue('--fg-accent').trim() === 'rgb(1, 2, 3)'"
    )


def test_failed_widgets_are_listed_and_grid_still_renders(page, live):
    page.goto(live.url)
    expect(page.locator('.fg-failures .fg-card[data-state="failed"]')).to_have_count(2)
    expect(page.locator('.fg-failures .fg-card[data-instance="bad-backend"]')).to_contain_text("bad-backend")
    expect(page.locator('.fg-grid > .fg-card[data-state="card"]')).to_have_count(2)


def test_unplaced_widget_goes_fullscreen_in_overlay_and_leaves_again(page, live_unplaced):
    page.goto(live_unplaced.url)
    expect(page.locator(".fg-grid > .fg-card")).to_have_count(1)
    expect(page.locator('.fg-grid > .fg-card iframe')).to_be_attached()
    page.wait_for_function("() => window.fgStreamOpen === true")
    live_unplaced.post_event("good-backend", "ping", {"n": 1})
    card = page.locator('.fg-overlay .fg-card[data-instance="good-backend"]')
    expect(card).to_have_attribute("data-state", "fullscreen")
    requests.post(live_unplaced.url + "/api/control/dismiss", timeout=5)
    expect(card).to_have_attribute("data-state", "hidden")


def test_page_opened_while_a_widget_already_holds_the_screen(page, live):
    live.post_event("good-backend", "ping", {"n": 1})
    page.goto(live.url)
    expect(page.locator(GOOD)).to_have_attribute("data-state", "fullscreen")
    expect(page.frame_locator(GOOD + " iframe").locator("#view")).to_have_text("fullscreen")


def test_display_retries_when_the_first_state_request_fails(page, live):
    calls = {"n": 0}

    def flaky(route):
        calls["n"] += 1
        if calls["n"] == 1:
            route.abort()
        else:
            route.continue_()

    page.route("**/api/state", flaky)
    page.goto(live.url)
    expect(page.locator(".fg-grid > .fg-card")).to_have_count(2, timeout=15000)


def test_display_picks_up_a_new_layout_after_the_server_restarts(page, live_process):
    live_process.start("widgets:\n  - {id: good-backend, col: 1, row: 1}\n  - {id: scheduled, col: 2, row: 1}\n")
    page.goto(live_process.url)
    expect(page.locator(".fg-grid > .fg-card")).to_have_count(2)
    page.wait_for_function("() => window.fgStreamOpen === true")
    live_process.start("widgets:\n  - {id: scheduled, col: 1, row: 1}\n")  # stop, change config, start again
    expect(page.locator(".fg-grid > .fg-card")).to_have_count(1, timeout=30000)
    expect(page.locator(SCHEDULED)).to_have_attribute("data-state", "card")


def test_the_pointer_stays_hidden_over_widget_cards(page, live):
    """The kiosk's pointer rests in the middle of the screen; a card under it must not show an arrow."""
    page.goto(live.url)
    page.wait_for_selector(".fg-card iframe")
    cursors = page.evaluate("""() => Array.from(document.querySelectorAll('.fg-card iframe')).map(frame => {
        const box = frame.getBoundingClientRect();
        const under = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return under.tagName === 'IFRAME' ? 'iframe' : getComputedStyle(under).cursor;
    })""")
    assert cursors and set(cursors) == {"none"}
