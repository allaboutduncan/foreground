"""Stocks widget backend: reads quotes from Yahoo Finance's chart endpoint (no API key) and caches them.

The endpoint is unofficial. It answers one symbol per request, and only to a browser-like User-Agent.
"""
import json
import math
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import abort, jsonify, request

# Module level so tests can replace them.
opener = urllib.request.urlopen
clock = time.time

API_URL = "https://query1.finance.yahoo.com/v8/finance/chart/"
# Yahoo answers 429 to urllib's own User-Agent, and also to a full Chrome one sent from Python. This one it accepts.
USER_AGENT = "Mozilla/5.0"
MAX_SYMBOLS = 5
TIMEOUT_SECONDS = 10
SYMBOL = re.compile(r"^[A-Z0-9.^=-]{1,12}$")
NO_QUOTE = {"name": None, "price": None, "change": None, "percent": None, "currency": None}


class NotFound(Exception):
    """Yahoo does not know the symbol."""


def parse_symbols(value) -> list:
    """The symbols in a setting: upper case, no duplicates, nothing Yahoo could not know, the first five."""
    if isinstance(value, (list, tuple)):
        value = ",".join(str(item) for item in value)
    symbols = []
    for part in re.split(r"[,\s]+", "" if value is None else str(value)):
        symbol = part.upper()
        if SYMBOL.match(symbol) and symbol not in symbols:
            symbols.append(symbol)
    return symbols[:MAX_SYMBOLS]


def build_url(symbol: str) -> str:
    return API_URL + urllib.parse.quote(symbol, safe="") + "?interval=1d&range=1d"


def _number(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"not a number: {value!r}")
    return float(value)


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def normalize(payload) -> dict:
    """Reduce one chart answer to what the page draws. Raises NotFound, or ValueError on a malformed answer."""
    try:
        chart = payload["chart"]
        error = chart.get("error")
        if isinstance(error, dict) and error.get("code") == "Not Found":
            raise NotFound()
        meta = chart["result"][0]["meta"]
        price = _number(meta.get("regularMarketPrice"))
        previous = _number(meta.get("chartPreviousClose"))
        symbol = _text(meta.get("symbol"))
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError(f"unexpected answer: {type(exc).__name__}") from exc
    if previous == 0 or not symbol:
        raise ValueError("no previous close or no symbol")
    change = price - previous
    return {
        "symbol": symbol,
        "name": _text(meta.get("shortName")) or _text(meta.get("longName")) or symbol,
        "price": price,
        "change": change,
        "percent": change / previous * 100,
        # An index is a number of points, whatever currency Yahoo files it under.
        "currency": None if meta.get("instrumentType") == "INDEX" else (_text(meta.get("currency")) or None),
    }


def setup(ctx):
    cache = {}  # symbol -> {"quote": dict or None, "error": None or "not_found", "fetched_at": float}; shared by placements
    lock = threading.Lock()

    def fetch(symbol: str) -> dict:
        asked = urllib.request.Request(build_url(symbol), headers={"User-Agent": USER_AGENT})
        try:
            with opener(asked, timeout=TIMEOUT_SECONDS) as response:
                return normalize(json.loads(response.read().decode("utf-8")))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NotFound() from exc
            raise

    def entry_for(symbol: str, max_age: float) -> dict:
        now = clock()
        cached = cache.get(symbol)
        if cached is None or now - cached["fetched_at"] >= max_age:
            try:
                cached = cache[symbol] = {"quote": fetch(symbol), "error": None, "fetched_at": now}
            except NotFound:
                cached = cache[symbol] = {"quote": None, "error": "not_found", "fetched_at": now}
            except Exception as exc:  # network down, Yahoo refusing, an answer of another shape
                ctx.log.warning("quote fetch failed for %s: %s: %s", symbol, type(exc).__name__, exc)
                last = cached["quote"] if cached else None
                return {**NO_QUOTE, **(last or {}), "symbol": symbol, "stale": last is not None, "error": "unavailable"}
        return {**NO_QUOTE, **(cached["quote"] or {}), "symbol": symbol, "stale": False, "error": cached["error"]}

    @ctx.blueprint.get("/quotes")
    def quotes():
        instance_id = request.args.get("instance") or ctx.instances()[0]
        if not ctx.has_instance(instance_id):
            abort(404)
        settings = ctx.settings(instance_id)
        symbols = parse_symbols(settings.get("symbols"))
        minutes = settings.get("refresh_minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, int):
            minutes = 5
        with lock:
            entries = [entry_for(symbol, max(1, minutes) * 60) for symbol in symbols]
        return jsonify({"configured": bool(symbols), "quotes": entries, "now": clock()})
