import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "open_meteo.json"
URL = "/api/widgets/weather/forecast?instance=weather"


class FakeOpener:
    def __init__(self):
        self.calls = 0
        self.urls = []
        self.fail = False
        self.body = FIXTURE.read_bytes()

    def __call__(self, url, timeout=None):
        self.calls += 1
        self.urls.append(url)
        if self.fail:
            raise urllib.error.URLError("network is down")
        return io.BytesIO(self.body)


@pytest.fixture
def weather_client(builtin_client):
    return builtin_client


@pytest.fixture
def weather_mod(builtin_app):
    return sys.modules["foreground_widget_weather"]


@pytest.fixture
def fake_opener(weather_mod):
    opener = FakeOpener()
    weather_mod.opener = opener
    return opener


@pytest.fixture
def sample_payload():
    return json.loads(FIXTURE.read_text())


def test_build_url_units(weather_mod):
    imperial = weather_mod.build_url(41.9, -87.6, "imperial")
    assert "temperature_unit=fahrenheit" in imperial
    assert "latitude=41.9" in imperial and "longitude=-87.6" in imperial
    assert "forecast_days=5" in imperial and "timezone=auto" in imperial
    assert "temperature_unit=celsius" in weather_mod.build_url(41.9, -87.6, "metric")


def test_normalize_shapes_payload(weather_mod, sample_payload):
    d = weather_mod.normalize(sample_payload, "imperial")
    assert set(d) == {"units", "current", "today", "days"}
    assert d["units"] == "imperial"
    assert d["current"] == {"temp": 41.0, "code": 3, "summary": "Overcast"}
    assert len(d["days"]) == 5 and set(d["days"][0]) == {"date", "high", "low", "code", "summary"}
    assert d["today"] == {"high": d["days"][0]["high"], "low": d["days"][0]["low"]}
    assert d["days"][1]["summary"] == "Snow"


def test_unknown_weather_code_is_unknown(weather_mod):
    assert weather_mod.summary_for(1234) == "Unknown"
    assert weather_mod.summary_for(0) == "Clear"
    assert weather_mod.summary_for(None) == "Unknown"


def test_result_is_cached_for_refresh_minutes(weather_client, weather_mod, fake_opener):
    weather_mod.clock = lambda: 1000.0
    first = weather_client.get(URL).get_json()
    assert first["stale"] is False and first["error"] is None and first["fetched_at"] == 1000.0
    weather_mod.clock = lambda: 1000.0 + 14 * 60
    weather_client.get(URL)
    assert fake_opener.calls == 1
    weather_mod.clock = lambda: 1000.0 + 16 * 60
    weather_client.get(URL)
    assert fake_opener.calls == 2


def test_failure_after_success_serves_last_good_marked_stale(weather_client, weather_mod, fake_opener):
    weather_mod.clock = lambda: 1000.0
    good = weather_client.get(URL).get_json()
    fake_opener.fail = True
    weather_mod.clock = lambda: 5000.0
    r = weather_client.get(URL).get_json()
    assert r["data"] == good["data"] and r["stale"] is True and r["error"]


def test_failure_with_no_history_gives_null_data(weather_client, fake_opener):
    fake_opener.fail = True
    r = weather_client.get(URL)
    assert r.status_code == 200 and r.get_json()["data"] is None and r.get_json()["error"]


def test_garbage_response_is_treated_as_a_failure(weather_client, fake_opener):
    fake_opener.body = b"<html>gateway timeout</html>"
    r = weather_client.get(URL).get_json()
    assert r["data"] is None and r["error"]


def test_response_missing_fields_is_treated_as_a_failure(weather_client, fake_opener):
    fake_opener.body = b'{"current": {}}'
    r = weather_client.get(URL).get_json()
    assert r["data"] is None and r["error"]


def test_unknown_instance_is_404(weather_client, fake_opener):
    assert weather_client.get("/api/widgets/weather/forecast?instance=nope").status_code == 404
    assert weather_client.get("/api/widgets/weather/forecast").status_code == 200  # defaults to the primary instance


def test_metric_instance_requests_celsius(make_builtin_app):
    app = make_builtin_app(config_text="widgets:\n  - {id: weather, col: 1, row: 1, settings: {latitude: 1.5, longitude: 2.5, units: metric}}\n")
    opener = FakeOpener()
    sys.modules["foreground_widget_weather"].opener = opener
    body = app.test_client().get(URL).get_json()
    assert "temperature_unit=celsius" in opener.urls[0] and body["data"]["units"] == "metric"
