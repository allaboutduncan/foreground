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
FAILURE_SECONDS = 60  # how long a failed fetch is remembered, so an outage is not asked about by every request
SYMBOL = re.compile(r"^[A-Z0-9.^=-]{1,12}$")
MAX_POINTS = 120  # of the day's prices sent to the page; a 6.5 hour session in 5 minute steps is 79
NO_QUOTE = {"name": None, "price": None, "change": None, "percent": None, "currency": None, "previous": None, "points": []}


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
    return API_URL + urllib.parse.quote(symbol, safe="") + "?interval=5m&range=1d"


def _is_number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def _number(value) -> float:
    if not _is_number(value):
        raise ValueError(f"not a number: {value!r}")
    return float(value)


def day_points(result) -> list:
    """The day's prices as [how far through the trading session, 0 to 1; price], for the line behind the card.

    Never raises: with nothing usable there is no line. The session's length is the trading period's, but its
    start is the day's own first price, because after the close Yahoo names the next session instead.
    """
    try:
        pairs = []
        for moment, price in zip(result["timestamp"], result["indicators"]["quote"][0]["close"]):
            if _is_number(moment) and _is_number(price) and (not pairs or moment > pairs[-1][0]):
                pairs.append((float(moment), float(price)))
        if len(pairs) < 2:
            return []
        length = pairs[-1][0] - pairs[0][0]
        try:
            period = result["meta"]["currentTradingPeriod"]["regular"]
            if _is_number(period["start"]) and _is_number(period["end"]) and period["end"] > period["start"]:
                length = float(period["end"] - period["start"])
        except (KeyError, TypeError):
            pass
        if len(pairs) > MAX_POINTS:
            step = math.ceil(len(pairs) / (MAX_POINTS - 1))
            pairs = pairs[:-1:step] + [pairs[-1]]
        start = pairs[0][0]
        return [[round(min(1.0, (moment - start) / length), 4), price] for moment, price in pairs]
    except (KeyError, IndexError, TypeError, AttributeError, ValueError, ZeroDivisionError):
        return []


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def normalize(payload) -> dict:
    """Reduce one chart answer to what the page draws. Raises NotFound, or ValueError on a malformed answer."""
    try:
        chart = payload["chart"]
        error = chart.get("error")
        if isinstance(error, dict) and error.get("code") == "Not Found":
            raise NotFound()
        result = chart["result"][0]
        meta = result["meta"]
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
        "previous": previous,
        "points": day_points(result),
    }


def setup(ctx):
    # symbol -> {"quote": dict or None, "error": None, "not_found" or "unavailable", "checked_at": float}; shared by placements
    cache = {}
    gates = {}  # symbol -> the lock held while Yahoo is asked about it
    guard = threading.Lock()  # for the two dicts only; never held while Yahoo is asked

    def fetch(symbol: str) -> dict:
        asked = urllib.request.Request(build_url(symbol), headers={"User-Agent": USER_AGENT})
        try:
            with opener(asked, timeout=TIMEOUT_SECONDS) as response:
                return normalize(json.loads(response.read().decode("utf-8")))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise NotFound() from exc
            raise

    def current(symbol: str, max_age: float):
        """The cache entry, if it is young enough to answer with. A failure is asked about again sooner."""
        cached = cache.get(symbol)
        limit = FAILURE_SECONDS if cached and cached["error"] == "unavailable" else max_age
        return cached if cached and clock() - cached["checked_at"] < limit else None

    def ask(symbol: str) -> dict:
        with guard:
            last = (cache.get(symbol) or {}).get("quote")
        try:
            return {"quote": fetch(symbol), "error": None, "checked_at": clock()}
        except NotFound:
            return {"quote": None, "error": "not_found", "checked_at": clock()}
        except Exception as exc:  # network down, Yahoo refusing, an answer of another shape
            ctx.log.warning("quote fetch failed for %s: %s: %s", symbol, type(exc).__name__, exc)
            return {"quote": last, "error": "unavailable", "checked_at": clock()}  # the last quote stays

    def entry_for(symbol: str, max_age: float) -> dict:
        with guard:
            cached = current(symbol, max_age)
            gate = gates.setdefault(symbol, threading.Lock())
        if cached is None:
            with gate:  # one request to Yahoo per symbol at a time; other symbols and placements are not held up
                with guard:
                    cached = current(symbol, max_age)  # another request may have just asked
                if cached is None:
                    cached = ask(symbol)
                    with guard:
                        cache[symbol] = cached
        quote = cached["quote"]
        stale = cached["error"] == "unavailable" and quote is not None
        return {**NO_QUOTE, **(quote or {}), "symbol": symbol, "stale": stale, "error": cached["error"]}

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
        entries = [entry_for(symbol, max(1, minutes) * 60) for symbol in symbols]
        return jsonify({"configured": bool(symbols), "quotes": entries, "now": clock()})
