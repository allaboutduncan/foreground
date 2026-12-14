"""The docs other people build against cannot drift from the code."""
import re
from pathlib import Path

import foreground
from foreground.config import load_config
from foreground.manifest import load_manifest

ROOT = Path(__file__).parent.parent
STATIC = Path(foreground.__file__).parent / "static"
WIDGETS = Path(foreground.__file__).parent / "widgets"


def builtin_manifests():
    return {p.name: load_manifest(p) for p in WIDGETS.iterdir() if p.is_dir()}


def test_every_theme_token_is_documented():
    tokens = set(re.findall(r"--fg-[a-z-]+", (STATIC / "theme.css").read_text()))
    doc = (ROOT / "docs" / "theming.md").read_text()
    assert tokens and all(t in doc for t in tokens)


def test_every_sdk_function_is_documented():
    doc = (ROOT / "docs" / "widgets.md").read_text()
    for name in ("ready", "on", "onView", "claim", "release", "api"):
        assert f"Foreground.{name}(" in doc


def test_every_ctx_member_is_documented():
    doc = (ROOT / "docs" / "widgets.md").read_text()
    for name in ("blueprint", "data_dir", "log", "settings", "instances", "connection", "has_instance", "on_event", "listen", "read", "emit", "claim", "release", "every"):
        assert f"ctx.{name}" in doc


def test_every_stable_hook_is_documented():
    doc = (ROOT / "docs" / "theming.md").read_text()
    for hook in (".fg-grid", ".fg-card", ".fg-overlay", ".fg-failures", ".fg-control", ".fg-control-row", ".fg-control-panel", ".fg-panel-row", "data-panel", ".fg-btn--show", ".fg-btn--dismiss", ".fg-btn--wake",
                 ".fg-control-layout", ".fg-control-devices", ".fg-device", ".fg-device-title", ".fg-device-row", ".fg-device-note", "data-device", "data-yam", "data-roku", ".roku-pad", ".roku-source", "data-pi", "data-fan", "data-heat", ".pi-temp", ".pi-mode",
                 ".fg-settings-list", ".fg-settings-item", ".fg-settings-inputs", ".fg-settings-input", ".fg-settings-item-name", ".fg-settings-item-detail", ".fg-settings-detail",
                 ".fg-sleep", ".fg-sleep-logo", ".fg-sleep-sky", ".fg-sleep-milk", "data-sleep",
                 "data-theme", "data-view", "data-widget", "data-instance", "data-state"):
        assert hook in doc


def test_the_control_panel_is_documented_for_widget_authors():
    doc = (ROOT / "docs" / "widgets.md").read_text()
    for needle in ("control: {label:", "| `control` |", "| `panel` |", "data-panel"):
        assert needle in doc, needle


def test_example_config_has_no_problems():
    cfg = load_config(ROOT / "config.example" / "foreground.yaml", builtin_manifests(), env={})
    assert cfg.problems == () and len(cfg.placements) == 5


def test_example_config_leaves_theme_to_the_environment():
    manifests = builtin_manifests()
    path = ROOT / "config.example" / "foreground.yaml"
    chosen = load_config(path, manifests, env={"FOREGROUND_THEME": "marquee", "FOREGROUND_APPEARANCE": "light"})
    assert (chosen.theme, chosen.appearance) == ("marquee", "light")
    default = load_config(path, manifests, env={})
    assert (default.theme, default.appearance) == ("dusk", "dark")


def test_readme_covers_what_a_new_user_needs():
    readme = (ROOT / "README.md").read_text()
    for needle in ("docker compose", "FOREGROUND_THEME", "EVENT_TOKEN", "/control", "custom.css", "kiosk", "MIT"):
        assert needle in readme


def test_time_zone_for_schedules_is_set_and_explained():
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "TZ:" in compose
    assert "TZ" in (ROOT / "README.md").read_text()
    assert "time zone" in (ROOT / "docs" / "widgets.md").read_text().lower()
    assert "tzdata" in (ROOT / "pyproject.toml").read_text()


def test_shell_scripts_keep_unix_line_endings_on_windows_checkouts():
    # A Windows checkout can turn LF into CRLF, and then the container cannot run "/bin/sh\r".
    attributes = (ROOT / ".gitattributes").read_text()
    assert "*.sh text eol=lf" in attributes
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert r"sed -i 's/\r$//' /app/entrypoint.sh" in dockerfile
    assert b"\r" not in (ROOT / "entrypoint.sh").read_bytes()


def test_themes_and_appearance_are_documented():
    theming = (ROOT / "docs" / "theming.md").read_text()
    for needle in ("Dusk", "Instrument", "Marquee", "appearance", "data-style", "data-appearance", "FOREGROUND_APPEARANCE",
                   ".fg-card-header", ".fg-card-name", ".fg-card-cell", ".fg-card-priority", ".fg-theme-option", ".fg-segment",
                   "static/themes", "LICENSES.md"):
        assert needle in theming, needle
    readme = (ROOT / "README.md").read_text()
    for needle in ("Dusk", "Instrument", "Marquee", "FOREGROUND_APPEARANCE", "appearance:"):
        assert needle in readme, needle
    compose = (ROOT / "docker-compose.yml").read_text()
    assert "FOREGROUND_THEME: dusk" in compose and "FOREGROUND_APPEARANCE: dark" in compose
    assert "info.style" in (ROOT / "docs" / "widgets.md").read_text() or "style" in (ROOT / "docs" / "widgets.md").read_text()
    claude = (ROOT / "CLAUDE.md").read_text()
    assert "static/themes" in claude and "appearance" in claude


def test_sleep_schedule_is_documented():
    readme = (ROOT / "README.md").read_text()
    for text in ("## Sleep schedule", "sleep:", "starfield", "?sleep=", "Wake", "/api/control/wake"):
        assert text in readme
    assert "sleep.py" in (ROOT / "CLAUDE.md").read_text()


def test_the_pi_fan_is_documented():
    readme = (ROOT / "README.md").read_text()
    for needle in ("### Raspberry Pi temperature and fan", "/dev/gpiochip0", "docker-compose.override.yml", "dtoverlay=gpio-fan", "on_at:", "off_at:", "temperature_unit:", "Fahrenheit"):
        assert needle in readme, needle
    assert "docker-compose.override.yml" in (ROOT / ".gitignore").read_text()
    assert "pi.py" in (ROOT / "CLAUDE.md").read_text()
