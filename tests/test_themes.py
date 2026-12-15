"""Themes (Dusk, Instrument, Marquee) and appearance (dark, light, auto)."""
import re
from pathlib import Path

import pytest
import yaml

import foreground
from foreground.config import APPEARANCES, THEMES, load_config

STATIC = Path(foreground.__file__).parent / "static"
COLOUR_TOKENS = [
    "--fg-bg", "--fg-surface", "--fg-surface-raised", "--fg-border", "--fg-text", "--fg-text-muted",
    "--fg-accent", "--fg-good", "--fg-warn", "--fg-bad", "--fg-on-status",
]
PLACED = "widgets:\n  - {id: good-backend, col: 1, row: 1}\n"


def test_the_three_themes_and_three_appearances():
    assert THEMES == ("dusk", "instrument", "marquee")
    assert APPEARANCES == ("dark", "light", "auto")


def test_theme_and_appearance_from_the_file(write_config, manifests):
    c = load_config(write_config("theme: instrument\nappearance: light\n"), manifests, env={})
    assert (c.theme, c.appearance, c.problems) == ("instrument", "light", ())


def test_defaults_are_dusk_and_dark(write_config, manifests):
    c = load_config(write_config("widgets: []\n"), manifests, env={})
    assert (c.theme, c.appearance) == ("dusk", "dark")


@pytest.mark.parametrize("old", ["dark", "light", "auto"])
def test_old_theme_values_are_read_as_the_appearance(write_config, manifests, old):
    c = load_config(write_config(f"theme: {old}\n"), manifests, env={})
    assert (c.theme, c.appearance, c.problems) == ("dusk", old, ())


@pytest.mark.parametrize(
    "text,env,expected",
    [
        ("widgets: []\n", {"FOREGROUND_THEME": "marquee", "FOREGROUND_APPEARANCE": "auto"}, ("marquee", "auto")),
        ("widgets: []\n", {"FOREGROUND_THEME": "light"}, ("dusk", "light")),  # old spelling in the environment
        ("theme: instrument\n", {"FOREGROUND_THEME": "marquee"}, ("instrument", "dark")),  # the file wins
        ("appearance: light\n", {"FOREGROUND_APPEARANCE": "dark"}, ("dusk", "light")),  # the file wins
        ("theme: light\n", {"FOREGROUND_THEME": "marquee"}, ("marquee", "light")),  # old file value + new env theme
        ("theme: instrument\nappearance: auto\n", {}, ("instrument", "auto")),
    ],
)
def test_precedence_file_then_environment_then_default(write_config, manifests, text, env, expected):
    c = load_config(write_config(text), manifests, env=env)
    assert (c.theme, c.appearance) == expected and c.problems == ()


def test_unknown_theme_falls_back_to_dusk_and_is_reported(write_config, manifests):
    c = load_config(write_config("theme: purple\n"), manifests, env={})
    assert c.theme == "dusk" and "theme" in c.problems[0]


def test_unknown_appearance_falls_back_to_dark_and_is_reported(write_config, manifests):
    c = load_config(write_config("appearance: sepia\n"), manifests, env={})
    assert c.appearance == "dark" and "appearance" in c.problems[0]


def test_unknown_environment_values_are_reported(write_config, manifests):
    c = load_config(write_config("widgets: []\n"), manifests, env={"FOREGROUND_THEME": "x", "FOREGROUND_APPEARANCE": "y"})
    assert (c.theme, c.appearance) == ("dusk", "dark") and len(c.problems) == 2


# -- API ---------------------------------------------------------------------


def test_state_reports_theme_and_appearance(make_app):
    s = make_app(config_text="theme: marquee\nappearance: auto\n").test_client().get("/api/state").get_json()
    assert (s["theme"], s["appearance"]) == ("marquee", "auto")


def test_settings_view_lists_the_themes_to_choose_from(client):
    view = client.get("/api/settings").get_json()
    assert [t["id"] for t in view["themes"]] == ["dusk", "instrument", "marquee"]
    assert all(t["name"] and t["description"] for t in view["themes"])
    assert [a["id"] for a in view["appearances"]] == ["dark", "light", "auto"]
    assert (view["theme"], view["appearance"]) == ("dusk", "dark")


def _save(client, **extra):
    view = client.get("/api/settings").get_json()
    body = {"grid": view["grid"], "widgets": [dict(e) for e in view["entries"]], **extra}
    return client.put("/api/settings", json=body)


def test_saving_a_theme_writes_the_file_and_applies_at_once(make_app, config_dir):
    c = make_app(config_text=PLACED).test_client()
    r = _save(c, theme="instrument", appearance="light")
    assert r.status_code == 200 and (r.get_json()["theme"], r.get_json()["appearance"]) == ("instrument", "light")
    saved = yaml.safe_load((config_dir / "foreground.yaml").read_text())
    assert (saved["theme"], saved["appearance"]) == ("instrument", "light")
    state = c.get("/api/state").get_json()
    assert (state["theme"], state["appearance"]) == ("instrument", "light")


def test_saving_without_a_theme_keeps_the_current_one(make_app, config_dir):
    c = make_app(config_text="theme: marquee\nappearance: auto\n" + PLACED).test_client()
    assert _save(c).status_code == 200
    state = c.get("/api/state").get_json()
    assert (state["theme"], state["appearance"]) == ("marquee", "auto")


@pytest.mark.parametrize("extra", [{"theme": "purple"}, {"appearance": "sepia"}, {"theme": 5}, {"appearance": ["dark"]}])
def test_saving_an_unknown_theme_or_appearance_is_refused_and_changes_nothing(make_app, config_dir, extra):
    c = make_app(config_text="theme: marquee\n" + PLACED).test_client()
    before = (config_dir / "foreground.yaml").read_text()
    r = _save(c, **extra)
    assert r.status_code == 400 and r.get_json()["problems"]
    assert (config_dir / "foreground.yaml").read_text() == before
    assert c.get("/api/state").get_json()["theme"] == "marquee"


def test_saving_a_theme_tells_open_pages_to_reload(make_app):
    app = make_app(config_text=PLACED)
    sub = app.extensions["foreground"].bus.subscribe()
    _save(app.test_client(), theme="marquee")
    messages = [sub.get(0.1) for _ in range(3)]
    assert any(m and m.topic == "core" and m.event == "reload" for m in messages)


# -- pages -------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/control", "/settings"])
def test_pages_are_served_with_the_chosen_theme(make_app, path):
    html = make_app(config_text="theme: instrument\nappearance: light\n").test_client().get(path).get_data(as_text=True)
    assert 'data-style="instrument"' in html and 'data-theme="light"' in html
    assert 'href="/static/themes/instrument.css"' in html
    assert html.index("/static/theme.css") < html.index("/static/themes/instrument.css") < html.index("/custom.css")


def test_auto_appearance_is_served_as_dark_until_the_browser_decides(make_app):
    html = make_app(config_text="appearance: auto\n").test_client().get("/").get_data(as_text=True)
    assert 'data-theme="dark"' in html and 'data-appearance="auto"' in html


# -- the theme stylesheets ---------------------------------------------------


@pytest.mark.parametrize("theme", THEMES)
def test_each_theme_defines_every_colour_for_dark_and_light(theme):
    css = (STATIC / "themes" / f"{theme}.css").read_text()
    for mode in ("dark", "light"):
        match = re.search(r':root:where\(\[data-theme="%s"\]\)\s*\{([^}]*)\}' % mode, css)
        assert match, f"{theme}: no {mode} palette"
        for token in COLOUR_TOKENS:
            assert re.search(r"%s\s*:" % re.escape(token), match.group(1)), f"{theme} {mode}: {token} missing"


@pytest.mark.parametrize("theme", THEMES)
def test_each_theme_bundles_its_fonts_and_loads_nothing_from_the_internet(theme):
    css = (STATIC / "themes" / f"{theme}.css").read_text()
    assert "http://" not in css and "https://" not in css and "@import" not in css
    urls = re.findall(r"url\(([^)]+)\)", css)
    assert urls, f"{theme}: no bundled fonts"
    for url in urls:
        url = url.strip("'\"")
        assert url.startswith("/static/fonts/") and (STATIC / url.removeprefix("/static/")).is_file(), url


def test_font_licences_ship_with_the_fonts():
    text = (STATIC / "fonts" / "LICENSES.md").read_text()
    for family in ("Figtree", "DM Mono", "IBM Plex Sans", "IBM Plex Mono", "Barlow", "Barlow Condensed", "Space Mono", "Source Serif 4"):
        assert family in text
    assert "SIL Open Font License" in text


def test_base_stylesheet_defines_the_new_shared_tokens():
    css = (STATIC / "theme.css").read_text()
    assert "--fg-on-status" in css and "--fg-font-display" in css


def test_theme_files_are_packaged():
    pyproject = (Path(foreground.__file__).parent.parent / "pyproject.toml").read_text()
    assert '"static/**/*"' in pyproject


SLEEP_TOKENS = ["--fg-sleep-bg", "--fg-sleep-sky-from", "--fg-sleep-sky-to", "--fg-sleep-star",
                "--fg-sleep-logo-1", "--fg-sleep-logo-2", "--fg-sleep-logo-3", "--fg-sleep-logo-4"]


@pytest.mark.parametrize("name", ["theme.css", *[f"themes/{t}.css" for t in THEMES]])
def test_sleep_colours_are_set_once_for_both_appearances(name):
    css = (STATIC / name).read_text()
    for token in SLEEP_TOKENS:
        assert len(re.findall(r"%s\s*:" % re.escape(token), css)) == 1, f"{name}: {token}"
    assert re.search(r"--fg-sleep-bg\s*:\s*#000000\s*;", css)


@pytest.mark.parametrize("theme", THEMES)
def test_sleep_logo_colours_are_the_themes_dark_status_colours(theme):
    css = (STATIC / "themes" / f"{theme}.css").read_text()
    dark = re.search(r':root:where\(\[data-theme="dark"\]\)\s*\{([^}]*)\}', css).group(1)
    shared = re.search(r"(?m)^:root\s*\{([^}]*)\}", css).group(1)

    def value(block, token):
        return re.search(r"%s\s*:\s*([^;]+);" % re.escape(token), block).group(1).strip()

    for n, token in enumerate(("--fg-accent", "--fg-good", "--fg-warn", "--fg-bad"), start=1):
        assert value(shared, f"--fg-sleep-logo-{n}") == value(dark, token), f"{theme}: --fg-sleep-logo-{n}"
