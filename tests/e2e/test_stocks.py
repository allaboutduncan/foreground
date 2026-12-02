import json
import sys

import pytest
import requests
from playwright.sync_api import expect

from foreground import PACKAGE_DIR
from tests.conftest import YahooOpener

AAPL = {"price": 351.19, "previous": 354.0, "name": "Apple Inc."}
MSFT = {"price": 420.5, "previous": 415.0, "name": "Microsoft Corporation"}
COLOURS = """e => {
  const probe = document.createElement("span");
  probe.style.color = "var(%s)";
  document.body.appendChild(probe);
  const wanted = getComputedStyle(probe).color;
  probe.remove();
  return [getComputedStyle(e).color, wanted];
}"""
FITS = "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth"


@pytest.fixture
def make_stocks(make_live):
    def make(symbols="AAPL, MSFT", quotes=None, failing=(), theme=None, **settings):
        settings = {"symbols": symbols, "carousel_seconds": 3, **settings}
        config = f"widgets:\n  - {{id: stocks, col: 1, row: 1, settings: {json.dumps(settings)}}}\n"
        live = make_live(config_text=(f"theme: {theme}\n" if theme else "") + config, widget_dirs=[PACKAGE_DIR / "widgets"])
        live.module = sys.modules["foreground_widget_stocks"]
        live.yahoo = live.module.opener = YahooOpener()
        live.yahoo.quotes = {"AAPL": dict(AAPL), "MSFT": dict(MSFT)} if quotes is None else quotes
        live.yahoo.failing = set(failing)
        return live

    return make


@pytest.fixture
def live_stocks(make_stocks):
    return make_stocks()


def frame(page, instance="stocks"):
    return page.frame_locator(f'.fg-card[data-instance="{instance}"] iframe')


def show_fullscreen(page, live):
    requests.post(live.url + "/api/control/show", json={"instance_id": "stocks"}, timeout=5)
    expect(frame(page).locator("html")).to_have_attribute("data-view", "fullscreen")


def test_a_quote_is_drawn(page, live_stocks):
    page.goto(live_stocks.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-stk-state", "quotes")
    expect(f.locator(".stk-symbol")).to_have_text("AAPL")
    expect(f.locator(".stk-name")).to_have_text("Apple Inc.")
    expect(f.locator(".stk-price")).to_have_text("$351.19")
    expect(f.locator(".stk-arrow")).to_have_text("▼")
    expect(f.locator(".stk-amount")).to_have_text("2.81")
    expect(f.locator(".stk-percent")).to_have_text("(0.79%)")
    expect(f.locator(".stk-body")).to_have_attribute("data-direction", "down")
    expect(f.locator(".stk-body")).to_have_attribute("data-stale", "false")
    expect(f.locator(".stk-empty")).to_be_hidden()


def test_down_is_the_bad_colour_and_up_the_good_colour(page, live_stocks):
    page.goto(live_stocks.url)
    f = frame(page)
    expect(f.locator(".stk-body")).to_have_attribute("data-direction", "down")
    shown, bad = f.locator(".stk-change").evaluate(COLOURS % "--fg-bad")
    assert shown == bad
    expect(f.locator(".stk-symbol")).to_have_text("MSFT")
    expect(f.locator(".stk-body")).to_have_attribute("data-direction", "up")
    expect(f.locator(".stk-arrow")).to_have_text("▲")
    expect(f.locator(".stk-amount")).to_have_text("5.50")
    expect(f.locator(".stk-percent")).to_have_text("(1.33%)")
    shown, good = f.locator(".stk-change").evaluate(COLOURS % "--fg-good")
    assert shown == good and good != bad


def test_the_carousel_turns_and_marks_its_dot(page, live_stocks):
    page.goto(live_stocks.url)
    f = frame(page)
    expect(f.locator(".stk-dot")).to_have_count(2)
    expect(f.locator(".stk-dot").nth(0)).to_have_attribute("data-on", "true")
    expect(f.locator(".stk-dot").nth(1)).to_have_attribute("data-on", "false")
    expect(f.locator(".stk-symbol")).to_have_text("MSFT")
    expect(f.locator(".stk-dot").nth(1)).to_have_attribute("data-on", "true")
    expect(f.locator(".stk-symbol")).to_have_text("AAPL")  # and round again


def test_one_symbol_has_no_dots(page, make_stocks):
    page.goto(make_stocks(symbols="AAPL").url)
    f = frame(page)
    expect(f.locator(".stk-price")).to_have_text("$351.19")
    expect(f.locator(".stk-dots")).to_be_hidden()


def test_unchanged_price_is_flat(page, make_stocks):
    page.goto(make_stocks(symbols="AAPL", quotes={"AAPL": {"price": 10.0, "previous": 10.0}}).url)
    f = frame(page)
    expect(f.locator(".stk-body")).to_have_attribute("data-direction", "flat")
    expect(f.locator(".stk-arrow")).to_have_text("")
    expect(f.locator(".stk-amount")).to_have_text("0.00")
    expect(f.locator(".stk-percent")).to_have_text("(0.00%)")


def test_unknown_symbol_takes_its_turn(page, make_stocks):
    page.goto(make_stocks(symbols="NOPE, AAPL").url)
    f = frame(page)
    expect(f.locator(".stk-symbol")).to_have_text("NOPE")
    expect(f.locator(".stk-price")).to_have_text("No quote")
    expect(f.locator(".stk-body")).to_have_attribute("data-direction", "none")
    expect(f.locator(".stk-change")).to_be_hidden()
    expect(f.locator(".stk-name")).to_have_text("")
    expect(f.locator(".stk-symbol")).to_have_text("AAPL")
    expect(f.locator(".stk-price")).to_have_text("$351.19")
    expect(f.locator(".stk-change")).to_be_visible()


def test_no_symbols_asks_for_setup(page, make_stocks):
    page.goto(make_stocks(symbols="").url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-stk-state", "setup")
    expect(f.locator(".stk-empty")).to_have_text("Add stock symbols in Settings")
    expect(f.locator(".stk-body")).to_be_hidden()


def test_yahoo_down_from_the_start(page, make_stocks):
    page.goto(make_stocks(failing={"*"}).url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-stk-state", "error")
    expect(f.locator(".stk-empty")).to_have_text("Stock prices are unavailable")
    expect(f.locator(".stk-body")).to_be_hidden()


def test_stale_quote_stays_on_screen(page, make_stocks):
    live = make_stocks(symbols="AAPL", refresh_minutes=1)
    live.module.clock = lambda: 1000.0
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-price")).to_have_text("$351.19")
    live.module.clock = lambda: 1000.0 + 120
    live.yahoo.failing = {"*"}
    page.reload()
    expect(f.locator(".stk-body")).to_have_attribute("data-stale", "true")
    expect(f.locator(".stk-price")).to_have_text("$351.19")
    expect(f.locator("html")).to_have_attribute("data-stk-state", "quotes")


def test_a_currency_the_browser_rejects_shows_a_plain_number(page, make_stocks):
    errors = []
    page.on("pageerror", lambda error: errors.append(error))
    live = make_stocks(symbols="VOD.L", quotes={"VOD.L": {"price": 105.95, "previous": 104.0, "currency": "GBp"}})
    page.goto(live.url)
    expect(frame(page).locator(".stk-price")).to_have_text("105.95")
    assert errors == []


def test_an_index_shows_a_plain_number_with_grouping(page, make_stocks):
    live = make_stocks(symbols="^GSPC", quotes={"^GSPC": {"price": 7404.2, "previous": 7344.73, "type": "INDEX"}})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-symbol")).to_have_text("^GSPC")
    expect(f.locator(".stk-price")).to_have_text("7,404.20")


def test_long_text_stays_inside_the_card(page, make_stocks):
    live = make_stocks(symbols="AAPL", quotes={"AAPL": {"price": 123456.78, "previous": 100000.0, "name": "Consolidated " * 6 + "Holdings"}})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-price")).to_have_text("$123,456.78")
    assert f.locator("html").evaluate(FITS)
    box, card = f.locator(".stk-name").bounding_box(), f.locator("body").bounding_box()
    assert box["x"] + box["width"] <= card["x"] + card["width"] + 0.5
    show_fullscreen(page, live)
    assert f.locator("html").evaluate(FITS)


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_every_theme_keeps_the_direction_colour_and_fits(page, make_stocks, theme):
    live = make_stocks(symbols="AAPL", theme=theme)
    page.goto(live.url)
    f = frame(page)
    expect(f.locator("html")).to_have_attribute("data-style", theme)
    expect(f.locator(".stk-price")).to_have_text("$351.19")
    shown, bad = f.locator(".stk-change").evaluate(COLOURS % "--fg-bad")
    assert shown == bad
    assert f.locator("html").evaluate(FITS)
    show_fullscreen(page, live)
    expect(f.locator(".stk-price")).to_be_visible()
    assert f.locator("html").evaluate(FITS)
    shown, bad = f.locator(".stk-change").evaluate(COLOURS % "--fg-bad")
    assert shown == bad


def test_a_small_price_keeps_the_digits_that_show_its_change(page, make_stocks):
    # A currency pair moves in the third and fourth decimal: to the cent it would read as unchanged.
    live = make_stocks(symbols="EURUSD=X", quotes={"EURUSD=X": {"price": 1.0543, "previous": 1.0506}})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-price")).to_have_text("$1.0543")
    expect(f.locator(".stk-body")).to_have_attribute("data-direction", "up")
    expect(f.locator(".stk-arrow")).to_have_text("▲")
    expect(f.locator(".stk-amount")).to_have_text("0.0037")
    expect(f.locator(".stk-percent")).to_have_text("(0.35%)")


def test_a_small_price_with_a_whole_cent_change_stays_short(page, make_stocks):
    live = make_stocks(symbols="AAPL", quotes={"AAPL": {"price": 5.25, "previous": 5.5}})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-price")).to_have_text("$5.25")
    expect(f.locator(".stk-amount")).to_have_text("0.25")
    expect(f.locator(".stk-body")).to_have_attribute("data-direction", "down")


# -- the day's prices behind the card ------------------------------------------

DOWN_DAY = [354.0, 353.0, 352.5, 351.19]


def xy(path):
    """The points of a path's d attribute, as (x, y) pairs."""
    numbers = [float(n) for n in path.replace("M", " ").replace("L", " ").replace("Z", " ").split()]
    return list(zip(numbers[0::2], numbers[1::2]))


def test_the_day_is_drawn_behind_the_card_as_far_as_it_has_got(page, make_stocks):
    live = make_stocks(symbols="AAPL", quotes={"AAPL": {**AAPL, "points": DOWN_DAY}})
    page.goto(live.url)
    f = frame(page)
    chart = f.locator(".stk-chart")
    expect(chart).to_be_visible()
    expect(chart).to_have_attribute("data-direction", "down")
    line = xy(f.locator(".stk-chart-line").get_attribute("d"))
    assert len(line) == 4 and line[0][0] == 0
    assert 3.5 < line[-1][0] < 4.2, "15 minutes into a 6.5 hour session"
    assert line[0][1] < line[-1][1], "the price fell, so the line ends lower on the card"
    assert all(0 <= y <= 100 for _, y in line)
    area = xy(f.locator(".stk-chart-area").get_attribute("d"))
    assert area[:4] == line and area[-2:] == [(line[-1][0], 100.0), (0.0, 100.0)]
    # yesterday's close is the day's first price here: the dashed line sits where the day began
    base = f.locator(".stk-chart-base")
    assert float(base.get_attribute("y1")) == float(base.get_attribute("y2")) == line[0][1]
    assert (base.get_attribute("x1"), base.get_attribute("x2")) == ("0", "100")
    shown, bad = f.locator(".stk-chart-line").evaluate(COLOURS.replace("getComputedStyle(e).color", "getComputedStyle(e).stroke") % "--fg-bad")
    assert shown == bad
    # the text stays on top
    assert f.locator(".stk-price").evaluate(
        "e => { const r = e.getBoundingClientRect(); const top = document.elementFromPoint(r.left + 4, r.top + r.height / 2); return e.contains(top); }")


def test_a_full_day_reaches_the_right_edge(page, make_stocks):
    live = make_stocks(symbols="MSFT", quotes={"MSFT": {**MSFT, "points": [415.0 + n * 0.07 for n in range(79)]}})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-chart")).to_have_attribute("data-direction", "up")
    line = xy(f.locator(".stk-chart-line").get_attribute("d"))
    assert len(line) == 79 and line[-1][0] == 100 and line[0][1] > line[-1][1]
    shown, good = f.locator(".stk-chart-line").evaluate(COLOURS.replace("getComputedStyle(e).color", "getComputedStyle(e).stroke") % "--fg-good")
    assert shown == good


def test_each_stock_brings_its_own_day_and_one_without_prices_has_none(page, make_stocks):
    live = make_stocks(symbols="AAPL, MSFT, NOPE", quotes={"AAPL": {**AAPL, "points": DOWN_DAY}, "MSFT": dict(MSFT)})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-symbol")).to_have_text("AAPL")
    expect(f.locator(".stk-chart")).to_be_visible()
    expect(f.locator(".stk-symbol")).to_have_text("MSFT")
    expect(f.locator(".stk-chart")).to_be_hidden()
    expect(f.locator(".stk-symbol")).to_have_text("NOPE")
    expect(f.locator(".stk-chart")).to_be_hidden()
    expect(f.locator(".stk-symbol")).to_have_text("AAPL")
    expect(f.locator(".stk-chart")).to_be_visible()


def test_a_day_that_never_moved_is_a_level_line(page, make_stocks):
    live = make_stocks(symbols="AAPL", quotes={"AAPL": {"price": 10.0, "previous": 10.0, "points": [10.0, 10.0, 10.0]}})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-chart")).to_have_attribute("data-direction", "flat")
    line = xy(f.locator(".stk-chart-line").get_attribute("d"))
    assert len({y for _, y in line}) == 1 and 0 < line[0][1] < 100


def test_no_chart_without_quotes(page, make_stocks):
    page.goto(make_stocks(symbols="").url)
    expect(frame(page).locator(".stk-empty")).to_be_visible()
    expect(frame(page).locator(".stk-chart")).to_be_hidden()


@pytest.mark.parametrize("theme", ["dusk", "instrument", "marquee"])
def test_the_chart_fills_the_card_in_every_theme(page, make_stocks, theme):
    live = make_stocks(symbols="AAPL", theme=theme, quotes={"AAPL": {**AAPL, "points": DOWN_DAY}})
    page.goto(live.url)
    f = frame(page)
    expect(f.locator(".stk-chart")).to_be_visible()
    for _ in range(2):
        w, h, bw, bh = f.locator(".stk-chart").evaluate(
            "e => { const r = e.getBoundingClientRect(); return [r.width, r.height, document.body.clientWidth, document.body.clientHeight]; }")
        assert (round(w), round(h)) == (bw, bh)
        show_fullscreen(page, live)
