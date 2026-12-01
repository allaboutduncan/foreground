import re
from datetime import datetime, timedelta, timezone

import pytest
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

BUILTIN_WIDGETS = PACKAGE_DIR / "widgets"

CONFIG = """
widgets:
  - {id: status, col: 1, row: 1}
"""


@pytest.fixture
def live_status(make_live):
    return make_live(config_text=CONFIG, widget_dirs=[BUILTIN_WIDGETS])


def facts(**extra):
    now = datetime.now(timezone.utc).astimezone()
    return dict({
        "meeting": {"title": "Design review", "ends_at": (now + timedelta(minutes=20)).isoformat()},
        "next_meeting": {"title": "Standup", "starts_at": (now + timedelta(minutes=40)).isoformat()},
    }, **extra)


def frame(page):
    return page.frame_locator('.fg-card[data-instance="status"] iframe')


def test_busy_during_a_meeting_names_the_meeting_under_way_not_the_next_one(page, live_status):
    page.goto(live_status.url)
    f = frame(page)
    live_status.post_event("status", "status", facts(mic_live=True))
    expect(f.locator(".status-word")).to_have_text("Busy")
    expect(f.locator(".status-line1")).to_have_text("Design review")
    expect(f.locator(".status-line2")).to_have_text(re.compile(r"^Until \d{1,2}:\d{2} [AP]M$"))


def test_busy_outside_a_meeting_still_names_the_next_one(page, live_status):
    page.goto(live_status.url)
    f = frame(page)
    live_status.post_event("status", "status", facts(mic_live=True, meeting=None))
    expect(f.locator(".status-word")).to_have_text("Busy")
    expect(f.locator(".status-line1")).to_have_text("Next: Standup")


# -- set by hand, from the control page --------------------------------------------

PANEL = '.fg-control-row[data-instance="status"] iframe.fg-control-panel'


def test_a_status_set_on_the_control_page_shows_on_the_card_and_takes_the_screen(page, context, live_status):
    page.goto(live_status.url)
    card = frame(page)
    expect(card.locator(".status-word")).to_have_text("Free")

    control = context.new_page()
    control.goto(live_status.url + "/control")
    panel = control.frame_locator(PANEL)
    expect(panel.locator(".status-panel-now")).to_have_text("No status set")
    panel.locator(".status-panel-text").fill("Deep work")
    panel.locator(".status-panel-color").select_option("bad")
    panel.locator(".status-panel-minutes").select_option("30")
    panel.locator(".status-panel-set").click()
    expect(panel.locator(".status-panel-now")).to_have_text(re.compile(r"^Now: Deep work, until \d{1,2}:\d{2} [AP]M$"))
    expect(control.locator('.fg-control-row[data-instance="status"]')).to_have_attribute("data-state", "holding")

    expect(card.locator(".status-word")).to_have_text("Deep work")
    expect(card.locator("html")).to_have_attribute("data-status", "focus")
    expect(card.locator(".status-line2")).to_have_text(re.compile(r"^Until "))
    assert card.locator("html").evaluate("e => e.style.getPropertyValue('--status-color')") == "var(--fg-bad)"
    expect(page.locator('.fg-card[data-instance="status"]')).to_have_attribute("data-state", "fullscreen")

    panel.locator(".status-panel-clear").click()
    expect(panel.locator(".status-panel-now")).to_have_text("No status set")
    expect(card.locator(".status-word")).to_have_text("Free")
    expect(page.locator('.fg-card[data-instance="status"]')).to_have_attribute("data-state", "card")


def test_a_timer_started_on_the_control_page_counts_down_on_the_card(page, context, live_status):
    page.goto(live_status.url)
    card = frame(page)
    control = context.new_page()
    control.goto(live_status.url + "/control")
    panel = control.frame_locator(PANEL)
    expect(panel.locator(".status-panel-left")).to_have_text("No timer")
    expect(panel.locator(".status-panel-pause")).to_be_hidden()

    panel.locator(".status-panel-timer-label").fill("Tea")
    panel.locator('.status-panel-presets [data-minutes="5"]').click()
    expect(panel.locator(".status-panel-left")).to_have_text(re.compile(r"^(5:00|4:5\d) left · Tea$"))
    expect(card.locator("html")).to_have_attribute("data-status", "timer")
    expect(card.locator(".status-word")).to_have_text(re.compile(r"^(5:00|4:5\d)$"))
    expect(card.locator(".status-line1")).to_have_text("Tea")
    expect(page.locator('.fg-card[data-instance="status"]')).to_have_attribute("data-state", "card")   # a timer never takes the screen

    panel.locator(".status-panel-pause").click()
    expect(panel.locator(".status-panel-left")).to_have_text(re.compile(r"^Paused (5:00|4:5\d) · Tea$"))
    expect(card.locator(".status-line2")).to_have_text("Paused")
    expect(panel.locator(".status-panel-resume")).to_be_visible()
    panel.locator(".status-panel-stop").click()
    expect(panel.locator(".status-panel-left")).to_have_text("No timer")
    expect(card.locator(".status-word")).to_have_text("Free")


def test_a_timer_under_a_busy_headline_is_a_line_of_detail(page, live_status):
    import requests

    page.goto(live_status.url)
    card = frame(page)
    requests.post(live_status.url + "/api/widgets/status/timer", json={"action": "start", "seconds": 600}, timeout=5)
    live_status.post_event("status", "status", {"mic_live": True})
    expect(card.locator(".status-word")).to_have_text("Busy")
    expect(card.locator(".status-line1")).to_have_text(re.compile(r"^(10:00|9:5\d) left$"))
