import json
import sys
import threading
from pathlib import Path

import pytest

import foreground
from tests.conftest import YAHOO_NOT_FOUND, YahooOpener

ROOT = Path(__file__).parent.parent
STATIC = Path(foreground.__file__).parent / "static"
URL = "/api/widgets/stocks/quotes?instance=stocks"
AAPL = {"price": 351.19, "previous": 354.0, "name": "Apple Inc."}
MSFT = {"price": 420.5, "previous": 415.0, "name": "Microsoft Corporation"}
KEYS = {"symbol", "name", "price", "change", "percent", "currency", "previous", "points", "stale", "error"}


def chart(symbol, price, previous, **meta):
    base = {"symbol": symbol, "shortName": symbol, "longName": symbol, "currency": "USD", "instrumentType": "EQUITY",
            "regularMarketPrice": price, "chartPreviousClose": previous}
    base.update(meta)
    return {"chart": {"result": [{"meta": {k: v for k, v in base.items() if v is not ...}}], "error": None}}


@pytest.fixture
def stocks_app(make_builtin_app):
    def make(settings, placements=1):
        rows = "".join(
            f"  - {{id: stocks, col: {n + 1}, row: 1, settings: {json.dumps(settings)}}}\n" for n in range(placements))
        app = make_builtin_app("widgets:\n" + rows)
        module = sys.modules["foreground_widget_stocks"]
        yahoo = YahooOpener()
        yahoo.quotes = {"AAPL": dict(AAPL), "MSFT": dict(MSFT)}
        module.opener = yahoo
        module.clock = lambda: 1000.0
        return app.test_client(), module, yahoo

    return make


@pytest.fixture
def mod(stocks_app):
    return stocks_app({})[1]


def by_symbol(client, url=URL):
    return {e["symbol"]: e for e in client.get(url).get_json()["quotes"]}


def test_parse_symbols(mod):
    assert mod.parse_symbols("aapl, msft  voo") == ["AAPL", "MSFT", "VOO"]
    assert mod.parse_symbols("AAPL,aapl,AAPL") == ["AAPL"]
    assert mod.parse_symbols("A,B,C,D,E,F,G") == ["A", "B", "C", "D", "E"]
    assert mod.parse_symbols("BRK-B ^GSPC EURUSD=X VOD.L") == ["BRK-B", "^GSPC", "EURUSD=X", "VOD.L"]
    assert mod.parse_symbols("AAPL, ../x, A?B, <b>, TOOLONGSYMBOL1, MSFT") == ["AAPL", "MSFT"]
    assert mod.parse_symbols(["aapl", "msft"]) == ["AAPL", "MSFT"]
    assert mod.parse_symbols(None) == [] and mod.parse_symbols("") == [] and mod.parse_symbols(7) == ["7"]


def test_build_url_quotes_the_symbol(mod):
    assert mod.build_url("^GSPC") == "https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?interval=5m&range=1d"


def test_normalize(mod):
    q = mod.normalize(chart("AAPL", 351.19, 354.0, shortName="Apple Inc."))
    assert q == {"symbol": "AAPL", "name": "Apple Inc.", "price": 351.19,
                 "change": pytest.approx(-2.81), "percent": pytest.approx(-0.7938, abs=1e-4), "currency": "USD",
                 "previous": 354.0, "points": []}


def test_normalize_name_falls_back(mod):
    assert mod.normalize(chart("AAPL", 1.0, 2.0, shortName=..., longName="Apple Long"))["name"] == "Apple Long"
    assert mod.normalize(chart("AAPL", 1.0, 2.0, shortName="", longName=...))["name"] == "AAPL"


def test_normalize_gives_an_index_no_currency(mod):
    assert mod.normalize(chart("^GSPC", 7404.2, 7344.73, instrumentType="INDEX"))["currency"] is None


def test_normalize_raises_not_found(mod):
    with pytest.raises(mod.NotFound):
        mod.normalize(YAHOO_NOT_FOUND)


@pytest.mark.parametrize("meta", [
    {"regularMarketPrice": None}, {"chartPreviousClose": 0}, {"chartPreviousClose": None},
    {"regularMarketPrice": "abc"}, {"regularMarketPrice": True}, {"regularMarketPrice": float("nan")},
])
def test_normalize_raises_on_a_malformed_answer(mod, meta):
    with pytest.raises(ValueError):
        mod.normalize(chart("AAPL", 351.19, 354.0, **meta))


@pytest.mark.parametrize("payload", [{}, {"chart": {"result": []}}, {"chart": None}, [], None])
def test_normalize_raises_on_an_answer_of_the_wrong_shape(mod, payload):
    with pytest.raises(ValueError):
        mod.normalize(payload)


def test_quotes_follow_the_setting_order(stocks_app):
    client, _, _ = stocks_app({"symbols": "msft, aapl"})
    answer = client.get(URL).get_json()
    assert answer["configured"] is True and answer["now"] == 1000.0
    assert [e["symbol"] for e in answer["quotes"]] == ["MSFT", "AAPL"]
    for e in answer["quotes"]:
        assert set(e) == KEYS and e["stale"] is False and e["error"] is None
    assert answer["quotes"][1]["name"] == "Apple Inc." and answer["quotes"][1]["price"] == 351.19


def test_request_carries_a_browser_user_agent(stocks_app):
    client, module, yahoo = stocks_app({"symbols": "AAPL"})
    client.get(URL)
    # Checked against Yahoo on 2026-12-01: Python's own name is refused with 429, and so is a full Chrome
    # name sent from Python. The bare token is accepted.
    assert yahoo.requests[0].get_header("User-agent") == "Mozilla/5.0"
    assert yahoo.requests[0].full_url == module.build_url("AAPL")


def test_quote_is_cached_for_refresh_minutes(stocks_app):
    client, module, yahoo = stocks_app({"symbols": "AAPL"})
    client.get(URL)
    module.clock = lambda: 1000.0 + 4 * 60
    client.get(URL)
    assert len(yahoo.requests) == 1
    module.clock = lambda: 1000.0 + 6 * 60
    client.get(URL)
    assert len(yahoo.requests) == 2


@pytest.mark.parametrize("minutes", [0, -3])
def test_refresh_minutes_below_one_counts_as_one(stocks_app, minutes):
    client, module, yahoo = stocks_app({"symbols": "AAPL", "refresh_minutes": minutes})
    client.get(URL)
    module.clock = lambda: 1030.0
    client.get(URL)
    assert len(yahoo.requests) == 1
    module.clock = lambda: 1061.0
    client.get(URL)
    assert len(yahoo.requests) == 2


def test_failure_after_success_serves_the_last_quote_marked_stale(stocks_app):
    client, module, yahoo = stocks_app({"symbols": "AAPL"})
    client.get(URL)
    module.clock = lambda: 5000.0
    yahoo.failing = {"*"}
    e = by_symbol(client)["AAPL"]
    assert (e["price"], e["name"], e["stale"], e["error"]) == (351.19, "Apple Inc.", True, "unavailable")
    module.clock = lambda: 5030.0
    assert by_symbol(client)["AAPL"] == e
    assert len(yahoo.requests) == 2  # not asked again while the failure is fresh
    module.clock = lambda: 5061.0
    yahoo.failing = set()
    e = by_symbol(client)["AAPL"]
    assert (e["price"], e["stale"], e["error"]) == (351.19, False, None)


def test_failure_with_no_quote_is_unavailable_and_is_retried_after_a_minute(stocks_app):
    client, module, yahoo = stocks_app({"symbols": "AAPL, MSFT"})
    yahoo.failing = {"AAPL"}
    quotes = by_symbol(client)
    assert quotes["AAPL"] == {"symbol": "AAPL", "name": None, "price": None, "change": None, "percent": None,
                              "currency": None, "previous": None, "points": [], "stale": False, "error": "unavailable"}
    assert quotes["MSFT"]["price"] == 420.5
    module.clock = lambda: 1059.0
    assert by_symbol(client)["AAPL"]["error"] == "unavailable"
    assert yahoo.symbols() == ["AAPL", "MSFT"]  # a failure is remembered for a minute
    module.clock = lambda: 1061.0
    yahoo.failing = set()
    assert by_symbol(client)["AAPL"]["price"] == 351.19
    assert yahoo.symbols() == ["AAPL", "MSFT", "AAPL"]


def test_unknown_symbol_is_not_found_and_cached(stocks_app):
    client, _, yahoo = stocks_app({"symbols": "NOPE"})
    e = by_symbol(client)["NOPE"]
    assert (e["error"], e["price"], e["stale"]) == ("not_found", None, False)
    client.get(URL)
    assert len(yahoo.requests) == 1


def test_not_found_in_a_200_answer_is_not_found(stocks_app):
    client, _, yahoo = stocks_app({"symbols": "NOPE"})
    yahoo.raw["NOPE"] = YAHOO_NOT_FOUND
    assert by_symbol(client)["NOPE"]["error"] == "not_found"


@pytest.mark.parametrize("raw", [chart("AAPL", None, 354.0), chart("AAPL", 351.19, 0), {"chart": {"result": []}}, [1, 2]])
def test_malformed_answer_is_unavailable_not_a_500(stocks_app, raw):
    client, _, yahoo = stocks_app({"symbols": "AAPL, MSFT"})
    yahoo.raw["AAPL"] = raw
    response = client.get(URL)
    assert response.status_code == 200
    quotes = {e["symbol"]: e for e in response.get_json()["quotes"]}
    assert quotes["AAPL"]["error"] == "unavailable" and quotes["AAPL"]["price"] is None
    assert quotes["MSFT"]["price"] == 420.5


@pytest.mark.parametrize("settings", [{}, {"symbols": " , "}, {"symbols": "<script>"}])
def test_no_symbols_is_not_configured(stocks_app, settings):
    client, _, yahoo = stocks_app(settings)
    assert client.get(URL).get_json() == {"configured": False, "quotes": [], "now": 1000.0}
    assert yahoo.requests == []


def test_symbols_as_a_yaml_list_is_a_config_problem_not_a_crash(make_builtin_app):
    app = make_builtin_app("widgets:\n  - {id: stocks, col: 1, row: 1, settings: {symbols: [aapl, msft]}}\n")
    sys.modules["foreground_widget_stocks"].opener = YahooOpener()
    client = app.test_client()
    state = client.get("/api/state")
    assert state.status_code == 200
    assert any("symbols" in problem for problem in state.get_json()["problems"])
    assert client.get(URL).get_json()["configured"] is False


def test_two_placements_share_the_cache(stocks_app):
    client, _, yahoo = stocks_app({"symbols": "AAPL"}, placements=2)
    first = by_symbol(client)["AAPL"]
    second = by_symbol(client, URL + "-2")["AAPL"]
    assert first == second and len(yahoo.requests) == 1


def test_removed_symbol_leaves_the_answer(stocks_app):
    from tests.test_settings import entry, put

    client, _, _ = stocks_app({"symbols": "AAPL, MSFT"})
    assert list(by_symbol(client)) == ["AAPL", "MSFT"]
    assert put(client, [entry("stocks", settings={"symbols": "MSFT"})]).status_code == 200
    assert list(by_symbol(client)) == ["MSFT"]


def test_unknown_instance_is_404(stocks_app):
    client, _, _ = stocks_app({"symbols": "AAPL"})
    assert client.get("/api/widgets/stocks/quotes?instance=nope").status_code == 404


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_each_theme_styles_stocks(theme):
    css = (STATIC / "themes" / f"{theme}.css").read_text()
    for part in (".stk-symbol", ".stk-price", ".stk-change"):
        assert f'html[data-widget="stocks"] {part}' in css, part
    if theme != "dusk":
        assert 'html[data-widget="stocks"] .stk-dot { border-radius: 0; }' in css
    stocks = [line for line in css.splitlines() if 'data-widget="stocks"' in line]
    assert not any("color:" in line and ".stk-change" in line for line in stocks), "up and down keep --fg-good and --fg-bad"


def test_stocks_is_documented():
    readme = (ROOT / "README.md").read_text()
    assert "| `stocks` |" in readme and "Thirteen built-in widgets" in readme and "Yahoo Finance" in readme
    for setting in ("symbols", "carousel_seconds", "refresh_minutes"):
        assert f"`{setting}`" in readme.split("| `stocks` |")[1].split("\n")[0]
    theming = (ROOT / "docs" / "theming.md").read_text()
    for hook in (".stk-body", ".stk-head", ".stk-symbol", ".stk-name", ".stk-price", ".stk-change", ".stk-arrow", ".stk-amount",
                 ".stk-percent", ".stk-dots", ".stk-dot", ".stk-empty", "stk-in", "data-stk-state", "data-direction", "data-stale",
                 ".stk-chart", ".stk-chart-line", ".stk-chart-area", ".stk-chart-base"):
        assert hook in theming, hook
    assert "`stocks`" in (ROOT / "CLAUDE.md").read_text()
    assert "day's prices" in readme.split("| `stocks` |")[1].split("\n")[0]


class SlowYahoo(YahooOpener):
    """Holds every request for SLOW until `release` is set."""

    def __init__(self):
        super().__init__()
        self.quotes = {"SLOW": {"price": 1.0, "previous": 2.0}, "AAPL": dict(AAPL)}
        self.asked, self.release = threading.Event(), threading.Event()

    def __call__(self, request, timeout=None):
        if self._symbol(request) == "SLOW":
            self.asked.set()
            assert self.release.wait(10)
        return super().__call__(request, timeout=timeout)


@pytest.fixture
def slow_app(make_builtin_app):
    app = make_builtin_app(
        "widgets:\n  - {id: stocks, col: 1, row: 1, settings: {symbols: SLOW}}\n"
        "  - {id: stocks, col: 2, row: 1, settings: {symbols: AAPL}}\n")
    module = sys.modules["foreground_widget_stocks"]
    yahoo = module.opener = SlowYahoo()
    module.clock = lambda: 1000.0
    yield app, yahoo
    yahoo.release.set()


def get_in_thread(app, url, results):
    thread = threading.Thread(target=lambda: results.append(app.test_client().get(url).get_json()), daemon=True)
    thread.start()
    return thread


def test_a_slow_symbol_does_not_hold_up_another_placement(slow_app):
    app, yahoo = slow_app
    slow, other = [], []
    waiting = get_in_thread(app, URL, slow)
    assert yahoo.asked.wait(5)
    get_in_thread(app, URL + "-2", other).join(5)
    assert other and other[0]["quotes"][0]["price"] == 351.19, "the second placement answered while the first still waited"
    assert slow == []
    yahoo.release.set()
    waiting.join(5)
    assert slow[0]["quotes"][0]["price"] == 1.0


def test_two_requests_for_one_slow_symbol_ask_yahoo_once(slow_app):
    app, yahoo = slow_app
    results = []
    first = get_in_thread(app, URL, results)
    assert yahoo.asked.wait(5)
    second = get_in_thread(app, URL, results)
    second.join(0.3)
    yahoo.release.set()
    first.join(5), second.join(5)
    assert [r["quotes"][0]["price"] for r in results] == [1.0, 1.0]
    assert yahoo.symbols() == ["SLOW"]


# -- the day's prices, for the chart behind the card ---------------------------

START = 1_796_135_400


def day(prices, start=START, step=300, session=(START, START + 23400), **meta):
    """A chart answer with a price every `step` seconds from `start`."""
    payload = chart("AAPL", 351.19, 354.0, **meta)
    result = payload["chart"]["result"][0]
    if session is not None:
        result["meta"]["currentTradingPeriod"] = {"regular": {"start": session[0], "end": session[1]}}
    result["timestamp"] = [start + step * n for n in range(len(prices))]
    result["indicators"] = {"quote": [{"close": list(prices)}]}
    return payload


def test_points_are_placed_along_the_trading_session(mod):
    # 4 prices, 5 minutes apart, in a session of 6.5 hours: the line has only just begun
    points = mod.normalize(day([354.0, 353.0, 352.5, 351.19]))["points"]
    assert points == [[0.0, 354.0], [pytest.approx(300 / 23400, abs=1e-4), 353.0],
                      [pytest.approx(600 / 23400, abs=1e-4), 352.5], [pytest.approx(900 / 23400, abs=1e-4), 351.19]]


def test_a_full_day_reaches_the_right_edge(mod):
    points = mod.normalize(day([350.0 + n for n in range(79)]))["points"]
    assert len(points) == 79 and points[0][0] == 0.0 and points[-1] == [1.0, 428.0]


def test_points_use_the_session_length_when_yahoo_names_the_next_session(mod):
    # After the close Yahoo's trading period is tomorrow's; the day's own first price is where the line starts.
    tomorrow = (START + 86400, START + 86400 + 23400)
    points = mod.normalize(day([1.0, 2.0, 3.0], step=11700, session=tomorrow))["points"]
    assert [x for x, _ in points] == [0.0, 0.5, 1.0]


def test_points_without_a_trading_period_span_the_card(mod):
    for session in (None, (START, START), (START, START - 5)):
        points = mod.normalize(day([1.0, 2.0, 3.0], session=session))["points"]
        assert [x for x, _ in points] == [0.0, 0.5, 1.0]


def test_points_never_pass_the_right_edge(mod):
    points = mod.normalize(day([1.0, 2.0, 3.0], step=20000))["points"]
    assert [x for x, _ in points] == [0.0, pytest.approx(20000 / 23400, abs=1e-4), 1.0]


def test_missing_prices_are_left_out_of_the_points(mod):
    points = mod.normalize(day([354.0, None, "x", True, float("nan"), 351.0]))["points"]
    assert [price for _, price in points] == [354.0, 351.0]
    assert points[1][0] == pytest.approx(1500 / 23400, abs=1e-4)


def test_one_price_is_not_a_line(mod):
    assert mod.normalize(day([354.0]))["points"] == []
    assert mod.normalize(day([354.0, None]))["points"] == []


def test_a_long_day_is_thinned_but_keeps_its_ends(mod):
    prices = [100.0 + n for n in range(1000)]
    points = mod.normalize(day(prices, step=20))["points"]
    assert len(points) <= mod.MAX_POINTS
    assert points[0] == [0.0, 100.0] and points[-1][1] == 1099.0


@pytest.mark.parametrize("broken", [
    {"timestamp": None}, {"timestamp": "abc"}, {"timestamp": [1, 2]}, {"timestamp": ["a", "b", "c", "d"]},
    {"indicators": None}, {"indicators": {"quote": []}}, {"indicators": {"quote": [{"close": None}]}}, {"indicators": []},
    {"timestamp": [5, 4, 3, 2]},
])
def test_a_broken_day_still_gives_the_quote(mod, broken):
    payload = day([354.0, 353.0, 352.5, 351.19])
    payload["chart"]["result"][0].update(broken)
    quote = mod.normalize(payload)
    assert quote["price"] == 351.19 and quote["previous"] == 354.0
    if broken != {"timestamp": [1, 2]}:
        assert quote["points"] == []


def test_the_route_carries_the_day(stocks_app):
    client, _, yahoo = stocks_app({"symbols": "AAPL, MSFT"})
    yahoo.quotes["AAPL"]["points"] = [354.0, 352.0, 351.19]
    quotes = by_symbol(client)
    assert quotes["AAPL"]["previous"] == 354.0 and len(quotes["AAPL"]["points"]) == 3
    assert quotes["MSFT"]["points"] == [] and quotes["MSFT"]["previous"] == 415.0
