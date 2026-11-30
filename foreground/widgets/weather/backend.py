"""Weather widget backend: fetches forecasts from Open-Meteo (no API key) and caches them."""
import json
import threading
import time
import urllib.parse
import urllib.request

from flask import abort, jsonify, request

# Module level so tests can replace them.
opener = urllib.request.urlopen
clock = time.time

API_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_DAYS = 5
TIMEOUT_SECONDS = 10

# WMO weather interpretation codes.
SUMMARIES = {
    0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Fog",
    51: "Drizzle", 53: "Drizzle", 55: "Drizzle", 56: "Drizzle", 57: "Drizzle",
    61: "Rain", 63: "Rain", 65: "Rain", 66: "Rain", 67: "Rain",
    71: "Snow", 73: "Snow", 75: "Snow", 77: "Snow",
    80: "Showers", 81: "Showers", 82: "Showers",
    85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm", 99: "Thunderstorm",
}


def summary_for(code) -> str:
    return SUMMARIES.get(code, "Unknown")


def build_url(latitude: float, longitude: float, units: str) -> str:
    query = {
        "latitude": latitude,
        "longitude": longitude,
        "current": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code",
        "forecast_days": FORECAST_DAYS,
        "timezone": "auto",
        "temperature_unit": "celsius" if units == "metric" else "fahrenheit",
    }
    return API_URL + "?" + urllib.parse.urlencode(query)


def normalize(payload: dict, units: str) -> dict:
    """Reduce an Open-Meteo response to what the frontend draws. Raises on a malformed payload."""
    current = payload["current"]
    daily = payload["daily"]
    days = [
        {"date": date, "high": float(high), "low": float(low), "code": code, "summary": summary_for(code)}
        for date, high, low, code in zip(
            daily["time"], daily["temperature_2m_max"], daily["temperature_2m_min"], daily["weather_code"]
        )
    ]
    if not days:
        raise ValueError("forecast has no days")
    return {
        "units": "metric" if units == "metric" else "imperial",
        "current": {
            "temp": float(current["temperature_2m"]),
            "code": current["weather_code"],
            "summary": summary_for(current["weather_code"]),
        },
        "today": {"high": days[0]["high"], "low": days[0]["low"]},
        "days": days,
    }


def setup(ctx):
    cache = {}  # instance_id -> {"data", "fetched_at"}
    lock = threading.Lock()

    def fetch(settings: dict) -> dict:
        if settings.get("latitude") is None or settings.get("longitude") is None:
            raise ValueError("latitude and longitude are not set")
        units = settings.get("units") or "imperial"
        with opener(build_url(settings["latitude"], settings["longitude"], units), timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return normalize(payload, units)

    @ctx.blueprint.get("/forecast")
    def forecast():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        settings = ctx.settings(instance_id)
        max_age = max(1, int(settings.get("refresh_minutes") or 15)) * 60
        with lock:
            entry = cache.get(instance_id)
            now = clock()
            if entry and now - entry["fetched_at"] < max_age:
                return jsonify({"data": entry["data"], "stale": False, "fetched_at": entry["fetched_at"], "error": None})
            try:
                data = fetch(settings)
            except Exception as exc:  # network down, bad response, missing settings
                ctx.log.warning("forecast fetch failed for %s: %s", instance_id, exc)
                error = f"{type(exc).__name__}: {exc}"
                if entry:
                    return jsonify({"data": entry["data"], "stale": True, "fetched_at": entry["fetched_at"], "error": error})
                return jsonify({"data": None, "stale": False, "fetched_at": None, "error": error})
            cache[instance_id] = {"data": data, "fetched_at": now}
            return jsonify({"data": data, "stale": False, "fetched_at": now, "error": None})
