from pathlib import Path

import pytest

import foreground
from foreground.manifest import load_manifest

# Each widget task adds its id here.
BUILTIN = ["clock", "iframe", "weather", "now-playing", "status", "slideshow", "calendar", "lastfm", "jellyfin", "spotify", "stocks", "stream"]
WIDGETS_DIR = Path(foreground.__file__).parent / "widgets"


@pytest.mark.parametrize("widget_id", BUILTIN)
def test_builtin_manifest_loads(widget_id):
    m = load_manifest(WIDGETS_DIR / widget_id)
    assert m.id == widget_id


def test_every_builtin_folder_is_listed():
    assert sorted(p.name for p in WIDGETS_DIR.iterdir() if p.is_dir() and not p.name.startswith("_")) == sorted(BUILTIN)


@pytest.mark.parametrize("widget_id", BUILTIN)
def test_builtin_frontend_loads_the_sdk_and_uses_no_hard_coded_colours(widget_id):
    import re

    html = (WIDGETS_DIR / widget_id / "index.html").read_text()
    assert '<script src="/static/sdk.js"></script>' in html
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", html), "use theme tokens, not literal colours"


def test_calendar_settings_are_picked_from_home_assistant():
    assert load_manifest(WIDGETS_DIR / "calendar").settings["calendars"].format == "entity:calendar"
    assert load_manifest(WIDGETS_DIR / "status").settings["meeting_calendars"].format == "entity:calendar"


def test_stream_settings():
    m = load_manifest(WIDGETS_DIR / "stream")
    assert m.multiple and m.settings["url"].required
    assert m.settings["kind"].choices == ("auto", "image", "video") and m.settings["kind"].default == "auto"
    assert m.settings["fit"].choices == ("contain", "cover") and m.settings["fit"].default == "contain"
    assert m.settings["refresh"].type == "int" and m.settings["refresh"].default == 0
