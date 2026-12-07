import re

import pytest
import yaml
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

BUILTIN_WIDGETS = PACKAGE_DIR / "widgets"

ITEM = '.fg-settings-item[data-widget="%s"]'
CARD = '.fg-settings-card[data-widget="%s"]'
FIELD = ' [data-setting="%s"] input'
ADD_ITEM = '.fg-settings-item[data-item="add"]'

CONFIG = """
widgets:
  - {id: clock, col: 1, row: 1}
  - {id: iframe, col: 2, row: 1, settings: {url: "__URL__/custom.css"}}
"""


def saved(live):
    return yaml.safe_load((live.config_dir / "foreground.yaml").read_text())


def open_settings(page, live):
    page.goto(live.url + "/settings")
    expect(page.locator(ITEM % "clock")).to_have_count(1)


def pick(page, widget_id, nth=0):
    """Open one placement's panel from the list."""
    page.locator(ITEM % widget_id).nth(nth).click()
    expect(page.locator(CARD % widget_id)).to_be_visible()
    return page.locator(CARD % widget_id)


def save(page):
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_attribute("data-kind", "ok")


def builtin(make_live):
    return make_live(config_text=CONFIG, widget_dirs=[BUILTIN_WIDGETS])


def test_every_widget_in_use_has_a_row_showing_where_it_is(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    expect(page.locator(ITEM % "clock")).to_have_attribute("data-mode", "grid")
    expect(page.locator(ITEM % "clock" + " .fg-settings-item-detail")).to_have_text("1,1")
    expect(page.locator(ITEM % "now-playing")).to_have_attribute("data-mode", "fullscreen")
    expect(page.locator(ITEM % "now-playing" + " .fg-settings-item-detail")).to_have_text("Full screen only")
    expect(page.locator('.fg-settings-item[data-item="grid"] .fg-settings-item-detail')).to_have_text("4 × 3")
    # Only the picked placement's panel is on the page.
    expect(page.locator(".fg-settings-card[data-widget]")).to_have_count(0)
    clock = pick(page, "clock")
    expect(page.locator(ITEM % "clock")).to_have_attribute("aria-current", "true")
    expect(page.locator(".fg-settings-map div")).to_have_count(2)
    expect(page.locator(".fg-settings-map")).to_be_visible()
    expect(clock.locator(FIELD % "hour12")).to_be_checked()
    expect(clock).to_contain_text("Time zone")


def test_a_widget_that_is_switched_off_has_no_row(page, make_live):
    live = make_live(config_text=CONFIG + "  - {id: weather, enabled: false}\n", widget_dirs=[BUILTIN_WIDGETS])
    open_settings(page, live)
    expect(page.locator(ITEM % "weather")).to_have_count(0)
    page.locator(ADD_ITEM).click()
    expect(page.locator('.fg-btn--add[data-widget="weather"]')).to_have_text("Weather")


def test_clock_settings_are_saved_and_reach_the_widget(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    clock = pick(page, "clock")
    clock.locator(FIELD % "hour12").uncheck()
    clock.locator(FIELD % "timezone").fill("Asia/Tokyo")
    save(page)
    assert saved(live)["widgets"][0]["settings"]["timezone"] == "Asia/Tokyo"
    expect(page.locator(CARD % "clock")).to_be_visible()  # the same panel is still open after a save

    page.goto(live.url + "/widgets/clock/?instance=clock")
    expect(page.locator(".clock-time")).to_have_text(re.compile(r"^\d\d:\d\d$"))
    shown = page.locator(".clock-time").inner_text()
    tokyo = page.evaluate("new Intl.DateTimeFormat('en-GB', {timeZone: 'Asia/Tokyo', hour: '2-digit', minute: '2-digit'}).format(new Date())")
    assert shown[:2] == tokyo[:2]


def test_removing_a_widget_takes_it_off_the_open_display(page, context, make_live):
    live = builtin(make_live)
    display = context.new_page()
    display.goto(live.url + "/")
    expect(display.locator('.fg-card[data-instance="clock"]')).to_have_count(1)
    display.wait_for_function("() => window.fgStreamOpen === true")

    open_settings(page, live)
    pick(page, "clock").locator(".fg-btn--remove").click()
    expect(page.locator(ITEM % "clock")).to_have_count(0)
    save(page)
    expect(display.locator('.fg-card[data-instance="clock"]')).to_have_count(0)
    expect(display.locator('.fg-card[data-instance="iframe"]')).to_have_count(1)
    assert saved(live)["widgets"][0]["enabled"] is False


def test_a_removed_widget_can_be_added_back_with_its_settings(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    clock = pick(page, "clock")
    clock.locator(FIELD % "timezone").fill("Asia/Tokyo")
    clock.locator(".fg-btn--remove").click()
    save(page)

    page.reload()
    expect(page.locator(ITEM % "iframe")).to_have_count(1)
    expect(page.locator(ITEM % "clock")).to_have_count(0)
    page.locator(ADD_ITEM).click()
    page.locator('.fg-btn--add[data-widget="clock"]').click()
    clock = page.locator(CARD % "clock")
    expect(clock).to_be_visible()  # adding opens the new placement's panel
    expect(clock.locator(FIELD % "timezone")).to_have_value("Asia/Tokyo")
    expect(clock.locator('[data-field="col"]')).to_have_value("1")  # where it was
    save(page)
    assert "enabled" not in saved(live)["widgets"][0]


def test_a_second_web_page_can_be_added(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    page.locator(ADD_ITEM).click()
    expect(page.locator('.fg-btn--add[data-widget="iframe"]')).to_contain_text("Another")
    expect(page.locator('.fg-btn--add[data-widget="clock"]')).to_have_count(0)  # in use, and takes one placement
    page.locator('.fg-btn--add[data-widget="iframe"]').click()
    expect(page.locator(ITEM % "iframe")).to_have_count(2)
    expect(page.locator(ITEM % "iframe").nth(1)).to_have_attribute("aria-current", "true")
    card = page.locator(CARD % "iframe")
    expect(card.locator('[data-field="col"]')).to_have_value("3")  # the first free cell
    card.locator(FIELD % "url").fill(live.url + "/api/state")
    save(page)
    page.goto(live.url + "/")
    expect(page.locator('.fg-card[data-instance="iframe-2"]')).to_have_count(1)


def test_a_save_with_problems_is_refused_and_explained(page, make_live):
    live = builtin(make_live)
    before = (live.config_dir / "foreground.yaml").read_text()
    open_settings(page, live)
    pick(page, "iframe").locator('[data-field="col"]').fill("1")  # on top of the clock
    expect(page.locator(".fg-settings-map div[data-clash]")).to_have_count(2)
    expect(page.locator(".fg-settings-item[data-clash]")).to_have_count(2)  # seen from the list too
    expect(page.locator(ITEM % "iframe" + " .fg-settings-item-detail")).to_have_text("1,1")
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_attribute("data-kind", "bad")
    expect(page.locator(".fg-control-problems")).to_contain_text("overlaps")
    assert (live.config_dir / "foreground.yaml").read_text() == before


def test_clicking_a_tile_on_the_map_opens_that_widget(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    pick(page, "clock")
    expect(page.locator(".fg-settings-map div[data-selected]")).to_have_count(1)
    page.locator(".fg-settings-map div:not([data-selected])").click()
    expect(page.locator(CARD % "iframe")).to_be_visible()
    expect(page.locator(CARD % "clock")).to_have_count(0)


def test_a_full_screen_only_widget_shows_no_position_or_map(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    card = pick(page, "now-playing")
    expect(card.locator(".fg-settings-position")).to_be_hidden()
    expect(page.locator(".fg-settings-map")).to_be_hidden()
    expect(card.locator(".fg-settings-mode option")).to_have_count(2)  # Off is the Remove button now
    card.locator(".fg-settings-mode").select_option("grid")
    expect(page.locator(ITEM % "now-playing")).to_have_attribute("data-mode", "grid")
    expect(page.locator(".fg-settings-map")).to_be_visible()
    expect(page.locator(".fg-settings-map div")).to_have_count(3)


def test_on_a_wide_screen_the_list_and_the_panel_sit_side_by_side(page, make_live):
    live = builtin(make_live)
    page.set_viewport_size({"width": 1280, "height": 800})
    open_settings(page, live)
    expect(page.locator(".fg-settings-list")).to_be_visible()
    expect(page.locator(".fg-settings-look")).to_be_visible()  # Look is open to begin with
    expect(page.locator(".fg-settings-back")).to_be_hidden()
    pick(page, "clock")
    expect(page.locator(".fg-settings-look")).to_be_hidden()
    listing = page.locator(".fg-settings-list").bounding_box()
    panel = page.locator(CARD % "clock").bounding_box()
    assert listing["x"] + listing["width"] <= panel["x"]


def test_on_a_phone_the_list_is_the_page_and_a_row_opens_its_panel(page, make_live):
    live = builtin(make_live)
    page.set_viewport_size({"width": 390, "height": 800})
    open_settings(page, live)
    expect(page.locator(".fg-settings-list")).to_be_visible()
    expect(page.locator(".fg-settings-detail")).to_be_hidden()
    pick(page, "clock")
    expect(page.locator(".fg-settings-list")).to_be_hidden()
    page.locator(".fg-settings-back").click()
    expect(page.locator(".fg-settings-list")).to_be_visible()
    expect(page.locator(".fg-settings-detail")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")  # nothing runs off the side


def test_a_widget_with_a_setup_page_links_to_it_from_each_saved_placement(page, make_live):
    live = make_live()  # the fixture widgets: good-backend names a setup page, scheduled does not
    page.goto(live.url + "/settings")
    link = pick(page, "good-backend").locator("a.fg-settings-setup")
    expect(link).to_have_count(1)
    expect(link).to_have_text("Set up")
    expect(link).to_have_attribute("href", "/api/widgets/good-backend/setup?instance=good-backend")
    expect(link).to_have_attribute("target", "_blank")
    expect(link).to_have_attribute("rel", "noopener")
    expect(pick(page, "scheduled").locator("a.fg-settings-setup")).to_have_count(0)


# -- connections ---------------------------------------------------------------

CONNECTION_ITEM = '.fg-settings-item[data-connection="home_assistant"]'
CONNECTION_CARD = '.fg-settings-card[data-connection="home_assistant"]'


def open_connection(page):
    page.locator(CONNECTION_ITEM).click()
    card = page.locator(CONNECTION_CARD)
    expect(card).to_be_visible()
    return card


def test_home_assistant_is_set_up_once_and_its_token_never_comes_back(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    expect(page.locator(CONNECTION_ITEM + " .fg-settings-item-detail")).to_have_text("Not set up")
    card = open_connection(page)
    card.locator(FIELD % "url").fill("ha.local")
    card.locator(FIELD % "token").fill("long-lived")
    save(page)
    assert saved(live)["connections"] == {"home_assistant": {"url": "ha.local", "token": "long-lived"}}
    expect(page.locator(CONNECTION_ITEM + " .fg-settings-item-detail")).to_have_text("Set up")

    page.reload()
    card = open_connection(page)
    expect(card.locator(FIELD % "url")).to_have_value("ha.local")
    expect(card.locator(FIELD % "token")).to_have_value("")
    expect(card.locator(FIELD % "token")).to_have_attribute("placeholder", re.compile("Saved"))
    assert "long-lived" not in page.content()
    save(page)   # the empty box keeps the stored token
    assert saved(live)["connections"]["home_assistant"]["token"] == "long-lived"

    # A new address needs its token typed again.
    card = open_connection(page)
    card.locator(FIELD % "url").fill("other.local")
    expect(card.locator(FIELD % "token")).to_have_attribute("placeholder", re.compile("again"))
    expect(page.locator(CONNECTION_ITEM + " .fg-settings-item-detail")).to_have_text("Not set up")


def test_the_test_button_says_whether_home_assistant_answers(page, make_live, monkeypatch):
    import io

    from foreground import connections

    asked = []

    def opener(request, timeout=None):
        asked.append((request.full_url, request.get_header("Authorization")))
        return io.BytesIO(b'{"message": "API running."}')

    monkeypatch.setattr(connections, "opener", opener)
    live = builtin(make_live)
    open_settings(page, live)
    card = open_connection(page)
    card.locator(".fg-btn--test").click()
    expect(card.locator(".fg-settings-test")).to_have_attribute("data-kind", "bad")   # nothing typed yet
    card.locator(FIELD % "url").fill("ha.local")
    card.locator(FIELD % "token").fill("typed")
    card.locator(".fg-btn--test").click()
    expect(card.locator(".fg-settings-test")).to_have_attribute("data-kind", "ok")
    assert asked == [("http://ha.local:8123/api/", "Bearer typed")]
    assert "connections" not in saved(live)   # testing saves nothing


# -- picking calendars from Home Assistant ---------------------------------------------

PICK = ' [data-setting="%s"] .fg-settings-pick'
CALENDAR_CONFIG = """
connections:
  home_assistant: {url: ha.local, token: abc}
widgets:
  - {id: clock, col: 1, row: 1}
  - {id: calendar, col: 2, row: 1, settings: {calendars: [calendar.family, calendar.gone]}}
  - {id: status, col: 3, row: 1}
"""


def home_assistant_with_calendars(monkeypatch):
    import io
    import json

    from foreground import connections

    states = [
        {"entity_id": "calendar.work", "state": "off", "attributes": {"friendly_name": "Work"}},
        {"entity_id": "calendar.family", "state": "off", "attributes": {"friendly_name": "Family"}},
        {"entity_id": "calendar.holidays", "state": "off", "attributes": {"friendly_name": "Holidays"}},
        {"entity_id": "light.desk", "state": "on", "attributes": {"friendly_name": "Desk"}},
    ]
    monkeypatch.setattr(connections, "opener", lambda request, timeout=None: io.BytesIO(json.dumps(states).encode()))


def test_calendars_are_picked_from_a_list_of_what_home_assistant_has(page, make_live, monkeypatch):
    home_assistant_with_calendars(monkeypatch)
    live = make_live(config_text=CALENDAR_CONFIG, widget_dirs=[BUILTIN_WIDGETS])
    open_settings(page, live)
    card = pick(page, "calendar")
    picker = card.locator(PICK % "calendars")
    summary = picker.locator("summary")
    # What is saved shows at once, also a calendar Home Assistant no longer has.
    expect(summary).to_have_text("Family, calendar.gone")
    expect(picker.locator(".fg-settings-pick-option")).to_have_count(4)   # three calendars and the missing one; no light
    expect(picker.locator(".fg-settings-pick-option").first).to_be_hidden()   # closed until asked
    summary.click()
    options = picker.locator(".fg-settings-pick-option")
    expect(options.nth(0)).to_be_visible()
    expect(picker.locator('input[value="calendar.family"]')).to_be_checked()
    expect(picker.locator('input[value="calendar.gone"]')).to_be_checked()
    expect(picker.locator('.fg-settings-pick-option[data-missing="true"]')).to_contain_text("not in Home Assistant")
    picker.locator('input[value="calendar.gone"]').uncheck()
    picker.locator('input[value="calendar.work"]').check()
    expect(summary).to_have_text("Family, Work")
    save(page)
    entry = [w for w in saved(live)["widgets"] if w["id"] == "calendar"][0]
    assert entry["settings"]["calendars"] == ["calendar.family", "calendar.work"]   # in the order they were chosen


def test_focus_picks_its_meeting_calendars_the_same_way(page, make_live, monkeypatch):
    home_assistant_with_calendars(monkeypatch)
    live = make_live(config_text=CALENDAR_CONFIG, widget_dirs=[BUILTIN_WIDGETS])
    open_settings(page, live)
    card = pick(page, "status")
    picker = card.locator(PICK % "meeting_calendars")
    expect(picker.locator("summary")).to_have_text("None chosen")
    picker.locator("summary").click()
    picker.locator('input[value="calendar.work"]').check()
    save(page)
    entry = [w for w in saved(live)["widgets"] if w["id"] == "status"][0]
    assert entry["settings"]["meeting_calendars"] == ["calendar.work"]


def test_without_home_assistant_calendars_are_typed_and_the_page_says_why(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    card = pick(page, "calendar")   # not in the file yet, so it is listed as full screen only
    expect(card.locator(' [data-setting="calendars"] .fg-settings-pick-note')).to_contain_text("Set up Home Assistant")
    expect(card.locator(PICK % "calendars")).to_have_count(0)
    card.locator(FIELD % "calendars").fill("calendar.work, calendar.family")
    save(page)
    entry = [w for w in saved(live)["widgets"] if w["id"] == "calendar"][0]
    assert entry["settings"]["calendars"] == ["calendar.work", "calendar.family"]


# -- the sleep schedule ---------------------------------------------------------

SCHEDULE = '.fg-settings-item[data-item="schedule"]'
EVERY_DAY = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def open_schedule(page):
    page.locator(SCHEDULE).click()
    expect(page.locator(".fg-settings-schedule")).to_be_visible()
    return page.locator(".fg-settings-schedule")


def pressed_days(row):
    return [day for day in EVERY_DAY if row.locator(f'.fg-schedule-day[data-day="{day}"]').get_attribute("aria-pressed") == "true"]


def test_schedule_row_says_off_then_opens_its_panel(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    expect(page.locator(SCHEDULE + " .fg-settings-item-detail")).to_have_text("Off")
    order = page.evaluate("""() => Array.from(document.querySelectorAll('.fg-settings-item')).map(i => i.dataset.item || '')""")
    assert order.index("grid") < order.index("schedule") < order.index("connection")
    panel = open_schedule(page)
    expect(panel.locator(".fg-schedule-shows .fg-segment-btn")).to_have_count(4)
    expect(panel.locator('.fg-segment-btn[data-show="black"]')).to_have_attribute("aria-pressed", "true")
    expect(panel.locator(".fg-schedule-time")).to_have_count(0)
    expect(panel.locator(".fg-schedule-note")).to_contain_text("Times follow the server's clock, now ")
    expect(panel.locator(".fg-schedule-note")).to_have_text(re.compile(r"now \d\d:\d\d\. Anything that takes the full screen still shows during sleep\.$"))


def test_adding_a_sleep_time_and_saving(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    panel = open_schedule(page)
    panel.locator(".fg-schedule-add").click()
    row = panel.locator(".fg-schedule-time")
    expect(row).to_have_count(1)
    expect(row.locator(".fg-schedule-start")).to_have_value("22:00")
    expect(row.locator(".fg-schedule-end")).to_have_value("07:00")
    assert pressed_days(row) == EVERY_DAY
    row.locator(".fg-schedule-start").fill("23:15")
    row.locator('.fg-schedule-day[data-day="sat"]').click()
    row.locator('.fg-schedule-day[data-day="sun"]').click()
    panel.locator('.fg-segment-btn[data-show="starfield"]').click()
    expect(page.locator(SCHEDULE + " .fg-settings-item-detail")).to_have_text("1 sleep time · Starfield")
    save(page)
    expect(page.locator(".fg-settings-message")).to_have_text("Saved. The display is updating.")
    assert saved(live)["sleep"] == {"show": "starfield", "times": [{"start": "23:15", "end": "07:00", "days": ["mon", "tue", "wed", "thu", "fri"]}]}
    panel = page.locator(".fg-settings-schedule")
    expect(panel).to_be_visible()   # the same panel is still open after a save
    row = panel.locator(".fg-schedule-time")
    expect(row.locator(".fg-schedule-start")).to_have_value("23:15")
    expect(panel.locator('.fg-segment-btn[data-show="starfield"]')).to_have_attribute("aria-pressed", "true")
    assert pressed_days(row) == ["mon", "tue", "wed", "thu", "fri"]


def test_existing_schedule_is_shown_and_a_time_can_be_removed(page, make_live):
    live = make_live(
        config_text=CONFIG + "sleep:\n  show: logo\n  times:\n"
        "    - {start: '22:30', end: '07:00', days: [mon, tue]}\n"
        "    - {start: '13:00', end: '14:00', days: [sat]}\n",
        widget_dirs=[BUILTIN_WIDGETS],
    )
    open_settings(page, live)
    expect(page.locator(SCHEDULE + " .fg-settings-item-detail")).to_have_text("2 sleep times · Logo")
    panel = open_schedule(page)
    rows = panel.locator(".fg-schedule-time")
    expect(rows).to_have_count(2)
    expect(rows.nth(0).locator(".fg-schedule-start")).to_have_value("22:30")
    expect(rows.nth(0).locator(".fg-schedule-end")).to_have_value("07:00")
    assert pressed_days(rows.nth(0)) == ["mon", "tue"]
    expect(rows.nth(1).locator(".fg-schedule-start")).to_have_value("13:00")
    assert pressed_days(rows.nth(1)) == ["sat"]
    rows.nth(0).locator(".fg-schedule-remove").click()
    expect(rows).to_have_count(1)
    expect(page.locator(SCHEDULE + " .fg-settings-item-detail")).to_have_text("1 sleep time · Logo")
    save(page)
    assert saved(live)["sleep"] == {"show": "logo", "times": [{"start": "13:00", "end": "14:00", "days": ["sat"]}]}


def test_a_time_with_no_day_is_refused_on_the_page(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    panel = open_schedule(page)
    panel.locator(".fg-schedule-add").click()
    for day in EVERY_DAY:
        panel.locator(f'.fg-schedule-day[data-day="{day}"]').click()
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_text("Pick at least one day for each sleep time.")
    expect(page.locator(".fg-settings-message")).to_have_attribute("data-kind", "bad")
    expect(page.locator(".fg-settings-schedule")).to_be_visible()
    assert "sleep" not in saved(live)


def test_same_start_and_end_is_refused_by_the_server(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    panel = open_schedule(page)
    panel.locator(".fg-schedule-add").click()
    panel.locator(".fg-schedule-start").fill("22:00")
    panel.locator(".fg-schedule-end").fill("22:00")
    page.locator(".fg-btn--save").click()
    expect(page.locator(".fg-settings-message")).to_have_text("Not saved. Fix the problems listed below.")
    expect(page.locator(".fg-control-problems")).to_contain_text("start and end are the same")


def test_preview_link_follows_the_choice(page, make_live):
    live = builtin(make_live)
    open_settings(page, live)
    panel = open_schedule(page)
    panel.locator('.fg-segment-btn[data-show="logo"]').click()
    preview = panel.locator(".fg-schedule-preview")
    expect(preview).to_have_attribute("href", re.compile(r"/\?sleep=logo$"))
    expect(preview).to_have_attribute("target", "_blank")
    expect(panel.locator(".fg-schedule-show-note")).to_have_text("The Foreground name drifting around the screen.")


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_schedule_panel_on_a_phone(page, make_live, theme):
    live = make_live(config_text=f"theme: {theme}\n" + CONFIG, widget_dirs=[BUILTIN_WIDGETS])
    page.set_viewport_size({"width": 400, "height": 800})
    open_settings(page, live)
    expect(page.locator(SCHEDULE)).to_be_visible()
    panel = open_schedule(page)
    panel.locator(".fg-schedule-add").click()
    expect(panel.locator(".fg-schedule-time")).to_have_count(1)
    expect(page.locator(".fg-settings-list")).to_be_hidden()
    assert page.evaluate("document.documentElement.scrollWidth <= 400")
    page.locator(".fg-settings-back").click()
    expect(page.locator(".fg-settings-list")).to_be_visible()
