"""Browser tests. Run with: pytest tests/e2e --browser-channel chrome (or after `playwright install chromium`)."""
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
from werkzeug.serving import make_server

from foreground import PACKAGE_DIR, create_app

FIXTURE_WIDGETS = Path(__file__).parent.parent / "fixtures" / "widgets"
BUILTIN_WIDGETS = PACKAGE_DIR / "widgets"

TWO_PLACED = """
widgets:
  - {id: good-backend, col: 1, row: 1}
  - {id: scheduled, col: 2, row: 1}
"""


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    args = list(browser_type_launch_args.get("args", []))
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        args.append("--no-sandbox")  # Chrome refuses to run sandboxed as root (containers, CI)
    return {**browser_type_launch_args, "args": args}


@pytest.fixture
def make_live(tmp_path):
    servers = []

    def make(config_text=TWO_PLACED, widget_dirs=None, custom_css=None, name="live"):
        root = tmp_path / f"{name}-{len(servers)}"
        config_dir, data_dir = root / "config", root / "data"
        config_dir.mkdir(parents=True)
        (config_dir / "foreground.yaml").write_text(config_text)
        if custom_css is not None:
            (config_dir / "custom.css").write_text(custom_css)
        app = create_app(
            config_dir=config_dir,
            widget_dirs=widget_dirs or [FIXTURE_WIDGETS],
            data_dir=data_dir,
            env={"EVENT_TOKEN": "secret"},
            start_scheduler=True,
        )
        server = make_server("127.0.0.1", 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}"
        servers.append((server, app))

        def post_event(widget_id, event, data=None):
            response = requests.post(
                f"{url}/api/events/{widget_id}",
                json={"event": event, "data": data or {}},
                headers={"Authorization": "Bearer secret"},
                timeout=5,
            )
            assert response.status_code == 202, response.text
            return response

        return SimpleNamespace(url=url, post_event=post_event, config_dir=config_dir, data_dir=data_dir, app=app)

    yield make
    for server, app in servers:
        server.shutdown()
        app.extensions["foreground"].scheduler.shutdown()


@pytest.fixture
def live(make_live):
    return make_live()


@pytest.fixture
def live_light_custom(make_live):
    return make_live(config_text="theme: light\n" + TWO_PLACED, custom_css=":root { --fg-accent: rgb(1, 2, 3); }")


@pytest.fixture
def live_unplaced(make_live):
    return make_live(config_text="widgets:\n  - {id: scheduled, col: 1, row: 1}\n")


@pytest.fixture
def live_with_overlap(make_live):
    return make_live(config_text="widgets:\n  - {id: good-backend, col: 1, row: 1}\n  - {id: scheduled, col: 1, row: 1}\n")
