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
