from playwright.sync_api import expect

ROW = '.fg-control-row[data-instance="%s"]'


def test_lists_every_instance_including_failed(page, live):
    page.goto(live.url + "/control")
    expect(page.locator(".fg-control-row")).to_have_count(4)  # good-backend, scheduled, bad-manifest, bad-backend
    expect(page.locator(ROW % "bad-backend")).to_have_attribute("data-state", "failed")
    expect(page.locator(ROW % "bad-backend")).to_contain_text("RuntimeError")
    expect(page.locator(ROW % "bad-backend" + " .fg-btn--show")).to_have_count(0)
    expect(page.locator(ROW % "good-backend")).to_have_attribute("data-state", "grid")


def test_show_pins_and_dismiss_releases(page, live):
    page.goto(live.url + "/control")
    expect(page.locator(".fg-btn--dismiss")).to_be_disabled()
    page.locator(ROW % "scheduled" + " .fg-btn--show").click()
    expect(page.locator(ROW % "scheduled")).to_have_attribute("data-state", "holding")
    expect(page.locator(".fg-btn--dismiss")).to_be_enabled()
    page.locator(".fg-btn--dismiss").click()
    expect(page.locator(ROW % "scheduled")).to_have_attribute("data-state", "grid")
    expect(page.locator(".fg-btn--dismiss")).to_be_disabled()


def test_rows_update_live_when_a_widget_claims(page, live):
    page.goto(live.url + "/control")
    expect(page.locator(".fg-control-row")).to_have_count(4)
    page.wait_for_function("() => window.fgStreamOpen === true")
    live.post_event("good-backend", "ping", {"n": 1})
    expect(page.locator(ROW % "good-backend")).to_have_attribute("data-state", "holding")


def test_dismissed_widget_that_is_still_claiming_shows_as_claiming(page, live):
    page.goto(live.url + "/control")
    page.wait_for_function("() => window.fgStreamOpen === true")
    live.post_event("good-backend", "ping", {"n": 1})
    expect(page.locator(ROW % "good-backend")).to_have_attribute("data-state", "holding")
    page.locator(".fg-btn--dismiss").click()
    expect(page.locator(ROW % "good-backend")).to_have_attribute("data-state", "claiming")


def test_config_problems_are_shown(page, live_with_overlap):
    page.goto(live_with_overlap.url + "/control")
    expect(page.locator(".fg-control-problems")).to_contain_text("overlaps")


def test_problems_box_is_hidden_when_there_are_none(page, live):
    page.goto(live.url + "/control")
    expect(page.locator(".fg-control-row")).to_have_count(4)
    expect(page.locator(".fg-control-problems")).to_be_hidden()


def test_control_page_uses_configured_theme(page, live_light_custom):
    page.goto(live_light_custom.url + "/control")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")


def test_unplaced_widget_row_says_it_is_not_on_the_grid(page, live_unplaced):
    page.goto(live_unplaced.url + "/control")
    expect(page.locator(ROW % "good-backend" + " .fg-control-detail")).to_have_text("Not on the grid")
    expect(page.locator(ROW % "scheduled" + " .fg-control-detail")).to_have_text("On the grid")


PANEL = ROW % "good-backend" + " iframe.fg-control-panel"


def test_a_widget_with_a_control_page_gets_a_panel_under_its_row(page, live):
    page.goto(live.url + "/control")
    expect(page.locator("iframe.fg-control-panel")).to_have_count(1)   # only good-backend declares one
    expect(page.locator(PANEL)).to_have_attribute("title", "Controls")
    panel = page.frame_locator(PANEL)
    expect(panel.locator(".panel-view")).to_have_text("panel good-backend")
    html = panel.locator("html")
    expect(html).to_have_attribute("data-panel", "good-backend")
    expect(html).to_have_attribute("data-view", "panel")
    assert html.get_attribute("data-widget") is None   # a theme's rules for the widget's card stay off its panel
    # The row still reads as a row: the name and Show on one line, the panel below at its content's height.
    name = page.locator(ROW % "good-backend" + " .fg-control-name").bounding_box()
    show = page.locator(ROW % "good-backend" + " .fg-btn--show").bounding_box()
    box = page.locator(PANEL).bounding_box()
    assert show["y"] < name["y"] + name["height"] and box["y"] >= show["y"] + show["height"]
    assert 20 < box["height"] < 200


def test_a_panel_receives_its_widgets_events(page, live):
    page.goto(live.url + "/control")
    page.wait_for_function("() => window.fgStreamOpen === true")
    panel = page.frame_locator(PANEL)
    expect(panel.locator(".panel-view")).to_have_text("panel good-backend")
    live.post_event("good-backend", "ping", {"n": 7})
    expect(panel.locator(".panel-seen")).to_have_text("7")
