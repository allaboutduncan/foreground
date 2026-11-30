"""Browser tests. Run with: pytest tests/e2e --browser-channel chrome (or after `playwright install chromium`)."""
import os
import socket
import subprocess
import sys
import threading
import time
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
        with socket.socket() as probe:  # pick the port first so config can refer to the server's own address
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        (config_dir / "foreground.yaml").write_text(config_text.replace("__URL__", url))
        if custom_css is not None:
            (config_dir / "custom.css").write_text(custom_css)
        app = create_app(
            config_dir=config_dir,
            widget_dirs=widget_dirs or [FIXTURE_WIDGETS],
            data_dir=data_dir,
            env={"EVENT_TOKEN": "secret"},
            start_scheduler=True,
        )
        server = make_server("127.0.0.1", port, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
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


BUILTIN_CONFIG = """
widgets:
  - {id: clock, col: 1, row: 1}
  - {id: clock, col: 2, row: 1, settings: {hour12: false, show_seconds: true}}
  - {id: iframe, col: 3, row: 1, settings: {url: "__URL__/api/state"}}
  - {id: iframe, col: 4, row: 1, settings: {url: "__URL__/custom.css"}}
  - {id: iframe, col: 1, row: 2, settings: {url: "javascript:alert(1)"}}
"""


@pytest.fixture
def live_builtin(make_live):
    return make_live(config_text=BUILTIN_CONFIG, widget_dirs=[BUILTIN_WIDGETS])


@pytest.fixture
def live_process(tmp_path):
    """The app in its own process, so a restart really drops open connections."""
    root = tmp_path / "process"
    config_dir, data_dir = root / "config", root / "data"
    config_dir.mkdir(parents=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    state = {"process": None}

    def stop():
        if state["process"] is not None:
            state["process"].terminate()
            state["process"].wait(timeout=10)
            state["process"] = None

    def start(config_text):
        stop()
        (config_dir / "foreground.yaml").write_text(config_text)
        env = dict(
            os.environ,
            FOREGROUND_CONFIG_DIR=str(config_dir),
            FOREGROUND_WIDGETS_DIR=str(FIXTURE_WIDGETS),
            FOREGROUND_DATA_DIR=str(data_dir),
            EVENT_TOKEN="secret",
        )
        state["process"] = subprocess.Popen(
            [sys.executable, "-m", "flask", "--app", "foreground:create_app()", "run", "--port", str(port)],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            cwd=str(Path(__file__).parent.parent.parent),
        )
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                if requests.get(url + "/api/state", timeout=1).status_code == 200:
                    return
            except requests.RequestException:
                time.sleep(0.2)
        raise RuntimeError("server process did not start")

    yield SimpleNamespace(url=url, start=start, stop=stop)
    stop()


@pytest.fixture
def live_instrument(make_live):
    return make_live(config_text="theme: instrument\n" + TWO_PLACED.replace("col: 2, row: 1", "col: 2, row: 1, width: 2"))


@pytest.fixture
def live_marquee_custom(make_live):
    return make_live(config_text="theme: marquee\n" + TWO_PLACED, custom_css=":root { --fg-accent: rgb(1, 2, 3); }")
