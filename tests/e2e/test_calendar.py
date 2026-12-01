import io
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

BUILTIN_WIDGETS = PACKAGE_DIR / "widgets"

CONFIG = """
connections:
  home_assistant: {url: ha.local, token: abc}
widgets:
  - {id: calendar, col: 1, row: 1, settings: {calendars: [calendar.work, calendar.family], max_events: 2, title: Work}}
  - {id: calendar, col: 2, row: 1}
  - {id: calendar, col: 3, row: 1, settings: {calendars: [calendar.family]}}
"""


def ha_events():
    """What Home Assistant answers for each calendar, by its entity id."""
    now = datetime.now(timezone.utc).astimezone()
    tomorrow = (now + timedelta(days=1)).date()

    def event(title, start, end):
        return {"summary": title, "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}}

    return {
        "calendar.work": [
            event("Design review", now - timedelta(minutes=20), now + timedelta(minutes=20)),
            event("Planning", now + timedelta(minutes=70), now + timedelta(minutes=100)),
        ],
        "calendar.family": [
            event("<b>Standup</b>", now + timedelta(minutes=40), now + timedelta(minutes=55)),
            {"summary": "Offsite", "start": {"date": tomorrow.isoformat()}, "end": {"date": (tomorrow + timedelta(days=1)).isoformat()}},
        ],
    }


@pytest.fixture
def live_calendar(make_live, monkeypatch):
    from foreground import connections

    live = make_live(config_text=CONFIG, widget_dirs=[BUILTIN_WIDGETS])
    live.payload = ha_events()

    def opener(request, timeout=None):
        entity = request.full_url.split("/api/calendars/")[1].split("?")[0]
        return io.BytesIO(json.dumps(live.payload[entity]).encode())

    monkeypatch.setattr(connections, "opener", opener)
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


def test_card_without_calendars_says_where_to_choose_them(page, live_calendar):
    page.goto(live_calendar.url)
    f = frame(page, "calendar-2")
    expect(f.locator(".cal-title")).to_have_text("Calendar")
    expect(f.locator(".cal-empty")).to_have_text("Choose calendars in Settings")
    expect(f.locator(".cal-event")).to_have_count(0)


def test_card_without_the_connection_says_where_to_set_it_up(page, make_live):
    live = make_live(config_text="widgets:\n  - {id: calendar, col: 1, row: 1, settings: {calendars: [calendar.work]}}\n",
                     widget_dirs=[BUILTIN_WIDGETS])
    page.goto(live.url)
    expect(frame(page, "calendar").locator(".cal-empty")).to_have_text("Connect Home Assistant in Settings")


def test_rows_say_which_calendar_they_came_from_when_there_is_more_than_one(page, live_calendar):
    page.goto(live_calendar.url)
    f = frame(page, "calendar")
    rows = f.locator(".cal-event")
    expect(rows).to_have_count(4)
    expect(f.locator("html")).to_have_attribute("data-calendars", "many")
    expect(rows.nth(0)).to_have_attribute("data-calendar", "1")   # Design review, from calendar.work
    expect(rows.nth(1)).to_have_attribute("data-calendar", "2")   # Standup, from calendar.family
    expect(rows.nth(0).locator(".cal-mark")).to_be_visible()
    first = rows.nth(0).locator(".cal-mark").evaluate("e => getComputedStyle(e).backgroundColor")
    second = rows.nth(1).locator(".cal-mark").evaluate("e => getComputedStyle(e).backgroundColor")
    assert first != second
    # One calendar: nothing to tell apart, so no markers.
    single = frame(page, "calendar-3")
    expect(single.locator(".cal-event")).to_have_count(2)
    expect(single.locator("html")).to_have_attribute("data-calendars", "one")
    expect(single.locator(".cal-mark").first).to_be_hidden()


def test_empty_calendar_says_nothing_is_coming_up(page, live_calendar):
    live_calendar.payload = {"calendar.work": [], "calendar.family": []}
    page.goto(live_calendar.url)
    expect(frame(page, "calendar").locator(".cal-empty")).to_have_text("Nothing coming up")


def test_rows_that_do_not_fit_are_left_out_rather_than_cut_off(page, live_calendar):
    now = datetime.now(timezone.utc).astimezone()
    live_calendar.payload["calendar.family"] = []
    live_calendar.payload["calendar.work"] = [
        {"summary": f"Meeting {n}", "start": {"dateTime": (now + timedelta(minutes=10 * n)).isoformat()},
         "end": {"dateTime": (now + timedelta(minutes=10 * n + 5)).isoformat()}}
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
