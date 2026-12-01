import io
import json
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

BUILTIN_WIDGETS = PACKAGE_DIR / "widgets"

CONFIG = """
widgets:
  - {id: calendar, col: 1, row: 1, settings: {address: 10.0.0.5, max_events: 2, title: Work}}
  - {id: calendar, col: 2, row: 1}
"""


def pi_state():
    now = datetime.now(timezone.utc).astimezone()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def event(title, start, end, all_day=False):
        return {"title": title, "start": start.isoformat(), "end": end.isoformat(), "all_day": all_day}

    return {"now": now.isoformat(), "events": [
        event("Design review", now - timedelta(minutes=20), now + timedelta(minutes=20)),
        event("<b>Standup</b>", now + timedelta(minutes=40), now + timedelta(minutes=55)),
        event("Planning", now + timedelta(minutes=70), now + timedelta(minutes=100)),
        event("Offsite", midnight + timedelta(days=1), midnight + timedelta(days=2), all_day=True),
    ]}


@pytest.fixture
def live_calendar(make_live):
    live = make_live(config_text=CONFIG, widget_dirs=[BUILTIN_WIDGETS])
    module = sys.modules["foreground_widget_calendar"]
    live.payload = pi_state()
    module.opener = lambda request, timeout=None: io.BytesIO(json.dumps(live.payload).encode())
    return live


def frame(page, instance):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def test_card_lists_what_is_coming_up_and_marks_the_event_under_way(page, live_calendar):
    page.goto(live_calendar.url)
    f = frame(page, "calendar")
    expect(f.locator(".cal-title")).to_have_text("Work")
    rows = f.locator(".cal-event")
    expect(rows).to_have_count(4)
    expect(rows.nth(0)).to_have_attribute("data-current", "true")
    expect(rows.nth(0).locator(".cal-time")).to_have_text("Now")
    expect(rows.nth(0).locator(".cal-name")).to_have_text("Design review")
    expect(rows.nth(1).locator(".cal-time")).to_have_text(re.compile(r"^\d{1,2}:\d{2} [AP]M$"))
    expect(rows.nth(1).locator(".cal-name")).to_have_text("<b>Standup</b>")  # drawn as text, never as markup
    expect(rows.nth(1)).to_be_visible()
    expect(rows.nth(2)).to_be_hidden()  # max_events: 2 on the card
    expect(f.locator(".cal-empty")).to_be_hidden()


def test_fullscreen_shows_every_event_the_next_one_large_and_day_headings(page, live_calendar):
    page.goto(live_calendar.url)
    f = frame(page, "calendar")
    expect(f.locator(".cal-event")).to_have_count(4)
    expect(f.locator(".cal-next")).to_be_hidden()
    requests.post(live_calendar.url + "/api/control/show", json={"instance_id": "calendar"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    expect(f.locator(".cal-event").nth(3)).to_be_visible()
    expect(f.locator(".cal-next-label")).to_have_text("Now")
    expect(f.locator(".cal-next-name")).to_have_text("Design review")
    expect(f.locator(".cal-next-time")).to_have_text(re.compile(r"^Until \d{1,2}:\d{2} [AP]M$"))
    expect(f.locator(".cal-day")).to_have_text(["Today", "Tomorrow"])
    # Found by its attribute, not its place: late in the evening the timed events fall on tomorrow too.
    expect(f.locator('.cal-event[data-all-day="true"] .cal-time')).to_have_text("All day")


def test_card_without_an_address_says_where_to_set_it(page, live_calendar):
    page.goto(live_calendar.url)
    f = frame(page, "calendar-2")
    expect(f.locator(".cal-title")).to_have_text("Calendar")
    expect(f.locator(".cal-empty")).to_have_text("Add your status-pi address in Settings")
    expect(f.locator(".cal-event")).to_have_count(0)


def test_empty_calendar_says_nothing_is_coming_up(page, live_calendar):
    live_calendar.payload["events"] = []
    page.goto(live_calendar.url)
    expect(frame(page, "calendar").locator(".cal-empty")).to_have_text("Nothing coming up")


def test_rows_that_do_not_fit_are_left_out_rather_than_cut_off(page, live_calendar):
    now = datetime.now(timezone.utc).astimezone()
    live_calendar.payload["events"] = [
        {"title": f"Meeting {n}", "start": (now + timedelta(minutes=10 * n)).isoformat(),
         "end": (now + timedelta(minutes=10 * n + 5)).isoformat(), "all_day": False}
        for n in range(1, 11)
    ]
    page.goto(live_calendar.url)
    f = frame(page, "calendar")
    expect(f.locator(".cal-event")).to_have_count(10)
    requests.post(live_calendar.url + "/api/control/show", json={"instance_id": "calendar"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    expect(f.locator('.cal-event[data-clipped="true"]').first).to_be_hidden()
    shown = f.locator('.cal-event[data-clipped="false"]')

    def overhang():
        list_box = f.locator(".cal-list").bounding_box()
        last = shown.nth(shown.count() - 1).bounding_box()
        return last["y"] + last["height"] - (list_box["y"] + list_box["height"])

    page.wait_for_timeout(1200)  # let the card finish growing to the full screen
    assert shown.count() >= 5
    assert overhang() <= 1
    # Back on the card, the first two rows (max_events: 2) are shown again.
    requests.post(live_calendar.url + "/api/control/dismiss", timeout=5)
    expect(f.locator("html")).not_to_have_attribute("data-view", "fullscreen")
    expect(f.locator(".cal-event").nth(1)).to_be_visible()
