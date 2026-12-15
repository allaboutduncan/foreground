import json
import subprocess
import sys
import time

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR

SCRIPT = PACKAGE_DIR / "widgets" / "claude-usage" / "foreground-usage.sh"
BACKGROUND = "e => getComputedStyle(document.body).backgroundImage"
FITS = "() => document.documentElement.scrollHeight <= document.documentElement.clientHeight + 1"


def statusline(five=6, week=11, now=None):
    now = now or time.time()
    return {
        "session_id": "s1", "cwd": "/Users/someone/code", "model": {"display_name": "Opus 5.5"},
        "cost": {"total_api_duration_ms": 58000},
        "context_window": {"total_input_tokens": 620000, "total_output_tokens": 2800},
        "prompt_cache": {"hit_ratio": 0.92},
        "rate_limits": {"five_hour": {"used_percentage": five, "resets_at": int(now + 3600)},
                        "seven_day": {"used_percentage": week, "resets_at": int(now + 3 * 86400)}},
    }


@pytest.fixture
def make_usage(make_live):
    def make(theme=None, **settings):
        rows = "".join(
            f"  - {{id: claude-usage, col: {n + 1}, row: 1, height: 2, settings: {json.dumps(dict(settings, background=bg))}}}\n"
            for n, bg in enumerate(("clay", "paper", "night", "theme")))
        live = make_live(config_text=(f"theme: {theme}\n" if theme else "") + "widgets:\n" + rows,
                         widget_dirs=[PACKAGE_DIR / "widgets"])
        live.module = sys.modules["foreground_widget_claude_usage"]
        return live

    return make


def frame(page, instance="claude-usage"):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def test_waits_for_claude_code_then_shows_a_report(page, make_usage):
    live = make_usage()
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-cu-state", "waiting")
    live.post_event("claude-usage", "statusline", statusline())
    expect(f.locator("html")).to_have_attribute("data-cu-state", "usage")
    expect(f.locator('.cu-limit[data-limit="five_hour"] .cu-percent')).to_have_text("6%")
    expect(f.locator('.cu-limit[data-limit="seven_day"] .cu-percent')).to_have_text("11%")
    expect(f.locator('.cu-limit[data-limit="five_hour"] .cu-reset')).to_contain_text("Resets")
    expect(f.locator('[data-stat="tokens"] dd')).to_have_text("622.8K")
    expect(f.locator('[data-stat="cache"] dd')).to_have_text("92%")
    expect(f.locator('[data-stat="active"] dd')).to_have_text("58s")
    expect(f.locator(".cu-plan")).to_have_text("Max")


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_each_background_draws_and_fits(page, make_usage, theme):
    live = make_usage(theme=theme)
    live.post_event("claude-usage", "statusline", statusline())
    page.goto(live.url)
    for instance, bg in (("claude-usage", "clay"), ("claude-usage-2", "paper"), ("claude-usage-3", "night"), ("claude-usage-4", "theme")):
        f = frame(page, instance)
        expect(f.locator("html")).to_have_attribute("data-cu-bg", bg)
        expect(f.locator("html")).to_have_attribute("data-cu-state", "usage")
        image = f.locator("body").evaluate(BACKGROUND)
        assert ("gradient" in image) == (bg != "theme"), (instance, image)
        assert f.locator("html").evaluate(FITS), instance


def test_full_screen_fits_and_keeps_the_header(page, make_usage):
    live = make_usage()
    live.post_event("claude-usage", "statusline", statusline())
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-cu-state", "usage")
    requests.post(live.url + "/api/control/show", json={"instance_id": "claude-usage"}, timeout=5)
    expect(f.locator("html")).to_have_attribute("data-view", "fullscreen")
    expect(f.locator(".cu-head")).to_be_in_viewport()
    assert f.locator("html").evaluate(FITS)


def test_the_reporter_script_posts_to_foreground(make_usage):
    live = make_usage()
    out = subprocess.run(["bash", str(SCRIPT), live.url, "secret"], input=json.dumps(statusline(five=42)),
                         capture_output=True, text=True, timeout=10)
    assert out.stdout.strip() == "5h 42% · week 11%"
    deadline = time.time() + 5
    while time.time() < deadline:
        state = requests.get(live.url + "/api/widgets/claude-usage/state", timeout=5).json()
        if state["windows"]["five_hour"]:
            break
        time.sleep(0.1)
    assert state["windows"]["five_hour"]["percent"] == 42
