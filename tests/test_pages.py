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
