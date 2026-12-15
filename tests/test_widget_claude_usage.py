"""Claude usage widget: Claude Code's status line posts its JSON here; the widget keeps the plan's limits."""
import json
import sys
from pathlib import Path

import pytest

import foreground

ROOT = Path(__file__).parent.parent
WIDGET = Path(foreground.__file__).parent / "widgets" / "claude-usage"
AUTH = {"Authorization": "Bearer secret"}
NOW = 1_800_000_000.0


def statusline(five=6, five_reset=NOW + 3600, week=11, week_reset=NOW + 5 * 86400, session="abc", **extra):
    """A status line payload shaped like Claude Code's documentation."""
    body = {
        "session_id": session,
        "session_name": "Fix the stocks chart",
        "transcript_path": "/Users/phillip/.claude/projects/x/abc.jsonl",
        "cwd": "/Users/phillip/code/foreground",
        "workspace": {"current_dir": "/Users/phillip/code/foreground", "project_dir": "/Users/phillip/code/foreground"},
        "model": {"id": "claude-opus-5-5", "display_name": "Opus 5.5"},
        "version": "2.1.340",
        "cost": {"total_cost_usd": 1.23, "total_duration_ms": 600000, "total_api_duration_ms": 58000},
        "context_window": {"total_input_tokens": 120000, "total_output_tokens": 2800, "context_window_size": 200000,
                           "used_percentage": 61.4},
        "prompt_cache": {"hit_ratio": 0.92, "warm": True},
        "rate_limits": {"five_hour": {"used_percentage": five, "resets_at": five_reset},
                        "seven_day": {"used_percentage": week, "resets_at": week_reset}},
    }
    body.update(extra)
    return body


@pytest.fixture
def rig(make_builtin_app):
    app = make_builtin_app("widgets:\n  - {id: claude-usage, col: 1, row: 1}\n")
    module = sys.modules["foreground_widget_claude_usage"]
    now = {"t": NOW}
    module.clock = lambda: now["t"]
    client = app.test_client()

    class Rig:
        pass

    r = Rig()
    r.app, r.client, r.module, r.now = app, client, module, now
    r.post = lambda data: client.post("/api/events/claude-usage", json={"event": "statusline", "data": data}, headers=AUTH)
    r.state = lambda: client.get("/api/widgets/claude-usage/state?instance=claude-usage").get_json()
    return r


def test_manifest_offers_three_claude_backgrounds_and_the_theme():
    from foreground.manifest import load_manifest
    m = load_manifest(WIDGET)
    assert m.settings["background"].choices == ("clay", "paper", "night", "theme")
    assert m.settings["background"].default == "clay"
    assert m.setup and m.setup.path == "setup"


def test_nothing_reported_yet(rig):
    state = rig.state()
    assert state["reported_at"] is None and state["session"] is None
    assert state["windows"] == {"five_hour": None, "seven_day": None}


def test_a_report_gives_both_limits_and_the_session(rig):
    assert rig.post(statusline()).status_code == 202
    state = rig.state()
    assert state["windows"]["five_hour"] == {"percent": 6, "resets_at": NOW + 3600, "reset": False, "seen_at": NOW}
    assert state["windows"]["seven_day"]["percent"] == 11
    assert state["session"] == {"id": "abc", "name": "Fix the stocks chart", "model": "Opus 5.5",
                                "context_tokens": 122800, "context_percent": 61.4, "cache_hit": 0.92,
                                "api_ms": 58000, "duration_ms": 600000, "seen_at": NOW}
    assert state["reported_at"] == NOW and state["now"] == NOW


def test_the_page_and_the_stream_never_see_paths_or_cost(rig):
    fg = rig.app.extensions["foreground"]
    subscription = fg.bus.subscribe()
    rig.post(statusline())
    seen = []
    while True:
        message = subscription.get(0.2)
        if message is None:
            break
        seen.append(message)
    text = json.dumps([m.data for m in seen]) + json.dumps(rig.state())
    for secret in ("/Users/phillip", "transcript", "cwd", "total_cost_usd", "1.23"):
        assert secret not in text, secret
    assert any(m.event == "changed" for m in seen)


def test_the_same_window_keeps_its_highest_percent(rig):
    """Two sessions report the same window; the one that heard Anthropic last may be the lower one."""
    rig.post(statusline(five=30, session="a"))
    rig.now["t"] += 10
    rig.post(statusline(five=25, five_reset=NOW + 3600 + 1, session="b"))
    assert rig.state()["windows"]["five_hour"]["percent"] == 30
    assert rig.state()["session"]["id"] == "b"


def test_a_new_window_replaces_the_old_one(rig):
    rig.post(statusline(five=80))
    rig.now["t"] += 3700
    assert rig.state()["windows"]["five_hour"]["reset"] is True
    rig.post(statusline(five=3, five_reset=rig.now["t"] + 5 * 3600))
    five = rig.state()["windows"]["five_hour"]
    assert five["percent"] == 3 and five["reset"] is False


def test_an_older_window_from_an_idle_session_is_ignored(rig):
    rig.post(statusline(five=3, five_reset=NOW + 4 * 3600))
    rig.post(statusline(five=90, five_reset=NOW + 600, session="old"))
    assert rig.state()["windows"]["five_hour"]["percent"] == 3


def test_a_report_without_limits_keeps_the_last_ones(rig):
    rig.post(statusline())
    rig.now["t"] += 5
    body = statusline(session="new")
    del body["rate_limits"]
    rig.post(body)
    state = rig.state()
    assert state["windows"]["five_hour"]["percent"] == 6 and state["session"]["id"] == "new"


def test_bad_values_are_left_out(rig):
    rig.post(statusline(five="lots", week=250, cwd=None,
                        context_window="nope", prompt_cache={"hit_ratio": 7}, model=None))
    state = rig.state()
    assert state["windows"]["five_hour"] is None
    assert state["windows"]["seven_day"]["percent"] == 100
    session = state["session"]
    assert session["context_tokens"] is None and session["cache_hit"] is None and session["model"] is None


def test_a_payload_with_nothing_useful_changes_nothing(rig):
    rig.post({"hello": "there"})
    assert rig.state()["reported_at"] is None


def test_state_survives_a_restart(make_builtin_app, tmp_path):
    config = "widgets:\n  - {id: claude-usage, col: 1, row: 1}\n"
    app = make_builtin_app(config, data_dir=tmp_path / "keep")
    sys.modules["foreground_widget_claude_usage"].clock = lambda: NOW
    app.test_client().post("/api/events/claude-usage", json={"event": "statusline", "data": statusline()}, headers=AUTH)
    again = make_builtin_app(config, data_dir=tmp_path / "keep")
    sys.modules["foreground_widget_claude_usage"].clock = lambda: NOW + 1
    state = again.test_client().get("/api/widgets/claude-usage/state?instance=claude-usage").get_json()
    assert state["windows"]["seven_day"]["percent"] == 11 and state["session"]["id"] == "abc"


def test_the_setup_page_is_served(rig):
    response = rig.client.get("/api/widgets/claude-usage/setup?instance=claude-usage")
    assert response.status_code == 200 and b"statusLine" in response.data


def test_the_reporter_script_ships_with_unix_line_endings():
    script = (WIDGET / "foreground-usage.sh").read_bytes()
    assert b"\r\n" not in script and script.startswith(b"#!/usr/bin/env bash")
    assert b"/api/events/claude-usage" in script and b'"event":"statusline"' in script


def test_is_themed_and_documented():
    for theme in ("dusk", "instrument", "marquee"):
        css = (Path(foreground.__file__).parent / "static" / "themes" / f"{theme}.css").read_text()
        assert 'html[data-widget="claude-usage"] .cu-percent' in css, theme
    theming = (ROOT / "docs" / "theming.md").read_text()
    for hook in (".cu-limit", ".cu-bar", ".cu-percent", ".cu-session", ".cu-spark", "data-cu-bg", "data-cu-state"):
        assert hook in theming, hook
    assert "| `claude-usage` |" in (ROOT / "README.md").read_text()
