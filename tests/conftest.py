import io
import json
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

FIXTURE_WIDGETS = Path(__file__).parent / "fixtures" / "widgets"


@pytest.fixture
def tmp_widget(tmp_path):
    """Create a widget folder with the given widget.yaml and an empty index.html."""

    def make(name: str, yaml_text: str) -> Path:
        folder = tmp_path / "w" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "widget.yaml").write_text(yaml_text)
        (folder / "index.html").write_text("")
        return folder

    return make


@pytest.fixture
def manifests(tmp_widget):
    """Manifests for clock, weather, iframe (required url) and now-playing."""
    from foreground.manifest import load_manifest

    specs = {
        "clock": "id: clock\nname: Clock\n",
        "weather": "id: weather\nname: Weather\n",
        "iframe": "id: iframe\nname: Iframe\nsettings:\n  url: {type: str, required: true}\n  refresh: {type: int, default: 0}\n",
        "now-playing": "id: now-playing\nname: Now Playing\npriority: 50\nsettings:\n  history_size: {type: int, default: 20}\n",
    }
    return {name: load_manifest(tmp_widget(name, text)) for name, text in specs.items()}


@pytest.fixture
def write_config(tmp_path):
    def write(text: str) -> Path:
        path = tmp_path / "foreground.yaml"
        path.write_text(text)
        return path

    return write


class FakeScheduler:
    """Records registrations instead of running them."""

    def __init__(self):
        self.everys = []
        self.crons = []

    def every(self, seconds, fn):
        self.everys.append((seconds, fn))

    def cron(self, expr, fn):
        self.crons.append((expr, fn))

    def start(self):
        pass

    def shutdown(self):
        pass


@pytest.fixture
def bus():
    from foreground.bus import EventBus

    return EventBus()


@pytest.fixture
def arbiter():
    from foreground.arbiter import FocusArbiter

    return FocusArbiter()


@pytest.fixture
def fake_scheduler():
    return FakeScheduler()


@pytest.fixture
def make_registry(tmp_path, bus, arbiter, fake_scheduler):
    from foreground.registry import Registry

    def make(extra_dir_with: Path | None = None, config: Path | None = None):
        dirs = [FIXTURE_WIDGETS]
        if extra_dir_with is not None:
            dirs.append(extra_dir_with.parent)
        registry = Registry(
            widget_dirs=dirs,
            config_path=config or (tmp_path / "missing.yaml"),
            data_dir=tmp_path / "data",
            bus=bus,
            arbiter=arbiter,
            scheduler=fake_scheduler,
            env={},
        )
        registry.load()
        return registry

    return make


@pytest.fixture
def reg(make_registry):
    return make_registry()


@pytest.fixture
def config_dir(tmp_path):
    path = tmp_path / "config"
    path.mkdir()
    return path


@pytest.fixture
def make_app(tmp_path, config_dir):
    from foreground import create_app

    def make(env=None, config_text=None, widget_dirs=None, data_dir=None):
        if config_text is not None:
            (config_dir / "foreground.yaml").write_text(config_text)
        app = create_app(
            config_dir=config_dir,
            widget_dirs=widget_dirs or [FIXTURE_WIDGETS],
            data_dir=data_dir or (tmp_path / "data"),
            env={"EVENT_TOKEN": "secret"} if env is None else env,
            start_scheduler=False,
        )
        app.testing = True
        return app

    return make


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def client(app):
    return app.test_client()


BUILTIN_WIDGETS = Path(__file__).parent.parent / "foreground" / "widgets"

BUILTIN_CONFIG = """
widgets:
  - {id: weather, col: 1, row: 1, settings: {latitude: 41.88, longitude: -87.63}}
"""


@pytest.fixture
def make_builtin_app(tmp_path, config_dir):
    """An app serving the real built-in widgets."""
    from foreground import create_app

    def make(config_text=BUILTIN_CONFIG, data_dir=None):
        (config_dir / "foreground.yaml").write_text(config_text)
        app = create_app(
            config_dir=config_dir,
            widget_dirs=[BUILTIN_WIDGETS],
            data_dir=data_dir or (tmp_path / "data"),
            env={"EVENT_TOKEN": "secret"},
            start_scheduler=False,
        )
        app.testing = True
        return app

    return make


@pytest.fixture
def builtin_app(make_builtin_app):
    return make_builtin_app()


@pytest.fixture
def builtin_client(builtin_app):
    return builtin_app.test_client()


class Raw(io.BytesIO):
    """An answer given as it is (a picture, a rendered template), with its content type."""

    def __init__(self, body: bytes, content_type: str = "text/plain"):
        super().__init__(body)
        self.body, self.content_type = body, content_type
        self.headers = {"Content-Type": content_type}


class HaOpener:
    """Stands in for Home Assistant: answers by path and records what was asked.

    An answer may be JSON, an exception to raise, a Raw to give as it is, or a callable taking the request.
    """

    def __init__(self, answers=None):
        self.answers = answers or {}
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        path = "/" + request.full_url.split("://", 1)[1].split("/", 1)[1].split("?")[0]
        answer = self.answers.get(path)
        if answer is None:
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b""))
        if callable(answer) and not isinstance(answer, Raw):
            answer = answer(request)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Raw):
            return Raw(answer.body, answer.content_type)
        return io.BytesIO(json.dumps(answer).encode())

    def paths(self):
        return ["/" + r.full_url.split("://", 1)[1].split("/", 1)[1].split("?")[0] for r in self.requests]


@pytest.fixture
def ha(monkeypatch):
    """Home Assistant as every widget and the settings page reach it."""
    from foreground import connections

    opener = HaOpener()
    monkeypatch.setattr(connections, "opener", opener)
    return opener


YAHOO_NOT_FOUND = {"chart": {"result": None, "error": {"code": "Not Found", "description": "No data found, symbol may be delisted"}}}


class YahooOpener:
    """Stands in for Yahoo Finance's chart endpoint: answers by the symbol in the path."""

    def __init__(self):
        self.quotes = {}      # symbol -> {"price", "previous", "name", "currency", "type", "points"}
        self.failing = set()  # symbols that cannot be reached; "*" fails every symbol
        self.raw = {}         # symbol -> a whole payload to answer with as it is
        self.requests = []

    @staticmethod
    def _symbol(request):
        return urllib.parse.unquote(request.full_url.split("/chart/", 1)[1].split("?")[0])

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        symbol = self._symbol(request)
        if "*" in self.failing or symbol in self.failing:
            raise urllib.error.URLError("network is down")
        if symbol in self.raw:
            return io.BytesIO(json.dumps(self.raw[symbol]).encode())
        quote = self.quotes.get(symbol)
        if quote is None:
            body = io.BytesIO(json.dumps(YAHOO_NOT_FOUND).encode())
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, body)
        name = quote.get("name", symbol)
        meta = {
            "symbol": symbol, "shortName": name, "longName": name,
            "currency": quote.get("currency", "USD"), "instrumentType": quote.get("type", "EQUITY"),
            "regularMarketPrice": quote["price"], "chartPreviousClose": quote["previous"],
        }
        result = {"meta": meta}
        if "points" in quote:  # the day so far, one price every 5 minutes of a 6.5 hour session
            start = 1_000_000
            meta["currentTradingPeriod"] = {"regular": {"start": start, "end": start + 78 * 300}}
            result["timestamp"] = [start + 300 * n for n in range(len(quote["points"]))]
            result["indicators"] = {"quote": [{"close": list(quote["points"])}]}
        return io.BytesIO(json.dumps({"chart": {"result": [result], "error": None}}).encode())

    def symbols(self):
        return [self._symbol(r) for r in self.requests]


class SleepClock:
    """Stands in for foreground.sleep.clock: local time, set by the test."""

    def __init__(self, text="2026-12-04 12:00"):
        self.set(text)

    def set(self, text):
        from datetime import datetime

        self.now = datetime.strptime(text, "%Y-%m-%d %H:%M")   # 2026-12-04 is a Friday

    def __call__(self):
        return self.now


@pytest.fixture
def sleep_clock(monkeypatch):
    """The sleep schedule's clock, set before the app is made. Starts at Friday 2026-12-04 12:00."""
    from foreground import sleep

    clock = SleepClock()
    monkeypatch.setattr(sleep, "clock", clock)
    return clock
