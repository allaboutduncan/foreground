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
