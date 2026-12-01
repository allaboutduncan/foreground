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
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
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

# What the backdrop draws for each code. Several summaries share one look.
CONDITIONS = {
    0: "clear", 1: "clear", 2: "partly-cloudy", 3: "cloudy",
    45: "fog", 48: "fog",
    51: "rain", 53: "rain", 55: "rain", 61: "rain", 63: "rain", 80: "rain", 81: "rain",
    65: "heavy-rain", 82: "heavy-rain",
    56: "sleet", 57: "sleet", 66: "sleet", 67: "sleet",
    71: "snow", 73: "snow", 75: "snow", 77: "snow", 85: "snow", 86: "snow",
    95: "storm", 96: "storm", 99: "storm",
}


def summary_for(code) -> str:
    return SUMMARIES.get(code, "Unknown")


def condition_for(code) -> str:
    if not isinstance(code, int) or isinstance(code, bool):
        return "unknown"
    return CONDITIONS.get(code, "unknown")


def build_url(latitude: float, longitude: float, units: str) -> str:
    query = {
        "latitude": latitude,
        "longitude": longitude,
        "current": "temperature_2m,weather_code,is_day",
        "daily": "temperature_2m_max,temperature_2m_min,weather_code",
        "forecast_days": FORECAST_DAYS,
        "timezone": "auto",
        "temperature_unit": "celsius" if units == "metric" else "fahrenheit",
    }
    return API_URL + "?" + urllib.parse.urlencode(query)


def build_geocode_url(postal_code: str, country: str) -> str:
    query = {"name": postal_code, "count": 10, "language": "en", "format": "json"}
    if country:
        query["countryCode"] = country.upper()
    return GEOCODE_URL + "?" + urllib.parse.urlencode(query)


def pick_place(payload: dict, postal_code: str) -> dict:
    """Choose the result that lists this postal code, else the first. Raises when there is none."""
    results = [r for r in (payload.get("results") or []) if isinstance(r, dict)]
    if not results:
        raise ValueError(f"no place found for ZIP code {postal_code}")
    wanted = postal_code.replace(" ", "").upper()
    for result in results:
        if wanted in [str(code).replace(" ", "").upper() for code in (result.get("postcodes") or [])]:
            return result
    return results[0]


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
            "condition": condition_for(current["weather_code"]),
            "is_day": current.get("is_day") != 0,  # missing counts as day
        },
        "today": {"high": days[0]["high"], "low": days[0]["low"]},
        "days": days,
    }


def setup(ctx):
    cache = {}  # instance_id -> {"data", "fetched_at", "where"}
    places = {}  # (postal code, country) -> (latitude, longitude, name); a ZIP code does not move
    lock = threading.Lock()

    def read_json(url: str) -> dict:
        with opener(url, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))

    def where(settings: dict) -> tuple:
        """What decides the forecast. A cached forecast is dropped when this changes."""
        return tuple(settings.get(key) for key in ("zip", "country", "latitude", "longitude", "units"))

    def locate(settings: dict) -> tuple:
        """(latitude, longitude, place name or None) from the ZIP code, else from the coordinates."""
        postal_code = str(settings.get("zip") or "").strip()
        if postal_code:
            key = (postal_code, str(settings.get("country") or "").strip().upper())
            if key not in places:
                place = pick_place(read_json(build_geocode_url(*key)), postal_code)
                places[key] = (float(place["latitude"]), float(place["longitude"]), place.get("name"))
            return places[key]
        if settings.get("latitude") is None or settings.get("longitude") is None:
            raise ValueError("set a ZIP code, or a latitude and longitude")
        return settings["latitude"], settings["longitude"], None

    def fetch(settings: dict) -> dict:
        latitude, longitude, place = locate(settings)
        units = settings.get("units") or "imperial"
        data = normalize(read_json(build_url(latitude, longitude, units)), units)
        data["place"] = place
        return data

    @ctx.blueprint.get("/forecast")
    def forecast():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        settings = ctx.settings(instance_id)
        max_age = max(1, int(settings.get("refresh_minutes") or 15)) * 60
        with lock:
            entry = cache.get(instance_id)
            if entry and entry["where"] != where(settings):
                entry = None  # the location or units were changed on the settings page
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
            cache[instance_id] = {"data": data, "fetched_at": now, "where": where(settings)}
            return jsonify({"data": data, "stale": False, "fetched_at": now, "error": None})
