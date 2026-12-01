import re

import yaml
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

BUILTIN_WIDGETS = PACKAGE_DIR / "widgets"

CARD = '.fg-settings-card[data-widget="%s"]'
FIELD = ' [data-setting="%s"] input'

CONFIG = """
widgets:
  - {id: clock, col: 1, row: 1}
  - {id: iframe, col: 2, row: 1, settings: {url: "__URL__/custom.css"}}
"""


def saved(live):
    return yaml.safe_load((live.config_dir / "foreground.yaml").read_text())


def open_settings(page, live):
    page.goto(live.url + "/settings")
    expect(page.locator(CARD % "clock")).to_have_count(1)


def save(page):
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_attribute("data-kind", "ok")


def builtin(make_live):
    return make_live(config_text=CONFIG, widget_dirs=[BUILTIN_WIDGETS])


def test_every_widget_has_a_card_showing_where_it_is(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    expect(page.locator(CARD % "clock")).to_have_attribute("data-mode", "grid")
    expect(page.locator(CARD % "now-playing")).to_have_attribute("data-mode", "fullscreen")
    expect(page.locator(".fg-settings-map div")).to_have_count(2)
    expect(page.locator(CARD % "clock" + FIELD % "hour12")).to_be_checked()
    expect(page.locator(CARD % "clock")).to_contain_text("Time zone")


def test_clock_settings_are_saved_and_reach_the_widget(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    clock = page.locator(CARD % "clock")
    clock.locator(FIELD % "hour12").uncheck()
    clock.locator(FIELD % "timezone").fill("Asia/Tokyo")
    save(page)
    assert saved(live)["widgets"][0]["settings"]["timezone"] == "Asia/Tokyo"

    page.goto(live.url + "/widgets/clock/?instance=clock")
    expect(page.locator(".clock-time")).to_have_text(re.compile(r"^\d\d:\d\d$"))
    shown = page.locator(".clock-time").inner_text()
    tokyo = page.evaluate("new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Tokyo', hour: '2-digit', minute: '2-digit'}).format(new Date())")
    assert shown[:2] == tokyo[:2]


def test_switching_a_widget_off_removes_it_from_the_open_display(page, context, make_live):
    live = builtin(make_live)
    display = context.new_page()
    display.goto(live.url + "/")
    expect(display.locator('.fg-card[data-instance="clock"]')).to_have_count(1)
    display.wait_for_function("() => window.fgStreamOpen === true")

    open_settings(page, live)
    page.locator(CARD % "clock" + " .fg-settings-mode").select_option("off")
    save(page)
    expect(display.locator('.fg-card[data-instance="clock"]')).to_have_count(0)
    expect(display.locator('.fg-card[data-instance="iframe"]')).to_have_count(1)
    assert saved(live)["widgets"][0]["enabled"] is False


def test_a_second_web_page_can_be_added(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    page.locator('.fg-btn--add[data-widget="iframe"]').click()
    cards = page.locator(CARD % "iframe")
    expect(cards).to_have_count(2)
    expect(cards.nth(1).locator('[data-field="col"]')).to_have_value("3")  # the first free cell
    cards.nth(1).locator(FIELD % "url").fill(live.url + "/api/state")
    save(page)
    page.goto(live.url + "/")
    expect(page.locator('.fg-card[data-instance="iframe-2"]')).to_have_count(1)


def test_a_save_with_problems_is_refused_and_explained(page, make_live):
    live = builtin(make_live)
    before = (live.config_dir / "foreground.yaml").read_text()
    open_settings(page, live)
    page.locator(CARD % "iframe" + ' [data-field="col"]').fill("1")  # on top of the clock
    expect(page.locator(".fg-settings-map div[data-clash]")).to_have_count(2)
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_attribute("data-kind", "bad")
    expect(page.locator(".fg-control-problems")).to_contain_text("overlaps")
    assert (live.config_dir / "foreground.yaml").read_text() == before


def test_a_widget_with_a_setup_page_links_to_it_from_each_saved_placement(page, make_live):
    live = make_live()  # the fixture widgets: good-backend names a setup page, scheduled does not
    page.goto(live.url + "/settings")
    link = page.locator(CARD % "good-backend" + " a.fg-settings-setup")
    expect(link).to_have_count(1)
    expect(link).to_have_text("Set up")
    expect(link).to_have_attribute("href", "/api/widgets/good-backend/setup?instance=good-backend")
    expect(link).to_have_attribute("target", "_blank")
    expect(link).to_have_attribute("rel", "noopener")
    expect(page.locator(CARD % "scheduled")).to_have_count(1)
    expect(page.locator(CARD % "scheduled" + " a.fg-settings-setup")).to_have_count(0)
