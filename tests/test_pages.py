import re

import pytest


def test_widget_index_served(client):
    r = client.get("/widgets/good-backend/?instance=good-backend")
    assert r.status_code == 200 and b"Foreground.ready" in r.data


@pytest.mark.parametrize(
    "path",
    [
        "/widgets/good-backend/static/../widget.yaml",
        "/widgets/good-backend/static/%2e%2e/backend.py",
        "/widgets/good-backend/static/..%2fbackend.py",
        "/widgets/good-backend/static/missing.png",
        "/widgets/good-backend/backend.py",
        "/widgets/bad-backend/",
        "/widgets/nope/",
    ],
)
def test_widget_file_routes_refuse_escapes_and_failed_widgets(client, path):
    assert client.get(path).status_code == 404


def test_custom_css_empty_when_absent_and_served_when_present(client, config_dir):
    r = client.get("/custom.css")
    assert (r.status_code, r.data, r.mimetype) == (200, b"", "text/css")
    (config_dir / "custom.css").write_text(":root{--fg-accent:red}")
    assert b"--fg-accent" in client.get("/custom.css").data


def test_a_widgets_control_panel_is_served_and_only_where_one_is_declared(client):
    r = client.get("/widgets/good-backend/control")
    assert r.status_code == 200 and b"panel-seen" in r.data
    assert client.get("/widgets/scheduled/control").status_code == 404
    assert client.get("/widgets/nope/control").status_code == 404


def test_display_page_has_the_sleep_layer_and_script(client):
    html = client.get("/").get_data(as_text=True)
    assert 'class="fg-sleep"' in html and "fg-sleep-sky" in html and "fg-sleep-logo" in html
    assert 0 <= html.index("/static/sleep.js") < html.index("/static/display.js")


def test_sleep_script_holds_no_literal_colours():
    from pathlib import Path

    import foreground

    script = (Path(foreground.__file__).parent / "static" / "sleep.js").read_text()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", script), "use theme tokens, not literal colours"


ICON_LINKS = ('rel="icon" href="/favicon.ico"', 'href="/static/brand/icon-32.png"',
              'href="/static/brand/icon-192.png"', 'rel="apple-touch-icon" href="/static/brand/apple-touch-icon.png"')


@pytest.mark.parametrize("path", ["/", "/control", "/settings",
                                  "/api/widgets/spotify/connect", "/api/widgets/claude-usage/setup"])
def test_every_page_names_the_favicons(builtin_client, path):
    html = builtin_client.get(path).get_data(as_text=True)
    for link in ICON_LINKS:
        assert link in html, f"{path}: {link}"


def test_the_favicon_and_icons_are_served(client):
    r = client.get("/favicon.ico")
    assert r.status_code == 200 and r.mimetype in ("image/vnd.microsoft.icon", "image/x-icon") and r.data[:4] == b"\0\0\1\0"
    for name in ("icon-32.png", "icon-192.png", "apple-touch-icon.png", "foreground-logo.png"):
        r = client.get(f"/static/brand/{name}")
        assert r.status_code == 200 and r.data[:8] == b"\x89PNG\r\n\x1a\n", name


def test_the_sleep_logo_is_the_foreground_logo(client):
    html = client.get("/").get_data(as_text=True)
    assert re.search(r'<div class="fg-sleep-logo"><img src="/static/brand/foreground-logo.png" alt="Foreground"', html)
