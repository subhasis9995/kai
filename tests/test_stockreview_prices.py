"""PS-12 / S-N2: two years of daily prices -> the facts a review needs (offline, fake Yahoo)."""
import datetime

import pytest

from kai.errors import NoSources
from kai.market import MarketQuote
from kai.stockreview.prices import chart_stats, fetch_prices

UTC = datetime.UTC


def series(days=500, start=100.0, step=0.1, shocks=None):
    """Daily closes for the last `days` calendar days ending 2026-10-07, with optional {days_ago: pct_move}."""
    end = datetime.datetime(2026, 10, 7, 10, 0, tzinfo=UTC)
    ts, close, price = [], [], start
    for i in range(days, -1, -1):
        price = price * (1 + (shocks or {}).get(i, 0)) + step
        ts.append(int((end - datetime.timedelta(days=i)).timestamp()))
        close.append(round(price, 2))
    return ts, close


def payload(ts, close, price=None):
    return {"chart": {"result": [{"meta": {"regularMarketPrice": price or close[-1], "regularMarketTime": ts[-1], "currency": "INR",
                                           "symbol": "TEST.NS", "longName": "Test Ltd", "chartPreviousClose": close[-2]},
                                  "timestamp": ts, "indicators": {"quote": [{"close": close, "high": close, "low": close}]}}]}}


def test_stats_basic_levels_and_changes():
    ts, close = series(shocks={300: 0.20, 40: -0.15})
    s = chart_stats(payload(ts, close), today=datetime.date(2026, 10, 7))
    assert s["last"] == close[-1] and s["as_of"].startswith("2026-10-07")
    assert s["high_52w"] >= s["last"] >= s["low_52w"]
    assert s["high_2y"] >= s["high_52w"]
    assert s["from_52w_high_pct"] <= 0 and isinstance(s["change_1y_pct"], float)
    assert s["drawdown_from_2y_high_pct"] <= 0


def test_the_biggest_one_day_moves_are_found_with_their_dates():
    ts, close = series(shocks={300: 0.20, 40: -0.15})
    s = chart_stats(payload(ts, close), today=datetime.date(2026, 10, 7))
    falls, rises = s["biggest_falls"], s["biggest_rises"]
    assert falls[0]["pct"] < -10 and rises[0]["pct"] > 10
    day = (datetime.date(2026, 10, 7) - datetime.timedelta(days=40)).isoformat()
    assert falls[0]["date"] == day


def test_missing_closes_are_skipped_not_fatal():
    ts, close = series(60)
    close[10] = None
    s = chart_stats(payload(ts, close), today=datetime.date(2026, 10, 7))
    assert s["last"] > 0


def test_no_data_raises_nosources():
    with pytest.raises(NoSources):
        chart_stats({"chart": {"result": None}}, today=datetime.date(2026, 10, 7))


async def test_fetch_resolves_the_name_then_reads_the_chart():
    ts, close = series(80)
    seen = []

    async def get(url, params):
        seen.append(url)
        if "search" in url:
            return {"quotes": [{"symbol": "TEST.NS", "quoteType": "EQUITY", "shortname": "Test"}]}
        return payload(ts, close)

    p = await fetch_prices("test", MarketQuote(get_json=get))
    assert p["symbol"] == "TEST.NS" and p["name"] == "Test Ltd" and p["stats"]["last"] == close[-1]
    assert any("/chart/TEST.NS" in u for u in seen)
