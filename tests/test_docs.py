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
    for name in ("blueprint", "data_dir", "log", "settings", "instances", "has_instance", "on_event", "emit", "claim", "release", "every"):
        assert f"ctx.{name}" in doc


def test_every_stable_hook_is_documented():
    doc = (ROOT / "docs" / "theming.md").read_text()
    for hook in (".fg-grid", ".fg-card", ".fg-overlay", ".fg-failures", ".fg-control", ".fg-control-row", ".fg-btn--show", ".fg-btn--dismiss", "data-theme", "data-view", "data-widget", "data-instance", "data-state"):
        assert hook in doc


def test_example_config_has_no_problems():
    cfg = load_config(ROOT / "config.example" / "foreground.yaml", builtin_manifests(), env={})
    assert cfg.problems == () and len(cfg.placements) == 5


def test_example_config_leaves_theme_to_the_environment():
    manifests = builtin_manifests()
    path = ROOT / "config.example" / "foreground.yaml"
    assert load_config(path, manifests, env={"FOREGROUND_THEME": "light"}).theme == "light"
    assert load_config(path, manifests, env={}).theme == "dark"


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
