"""PF-12: market_quote - typo-tolerant name -> NSE symbol -> last price with the exchange's own timestamp."""
import datetime

import pytest
from tests.test_cognition import env  # noqa: F401

from kai.errors import NoSources, ProviderDown, Validation
from kai.market import MarketQuote, _name_of, register_market_tools
from kai.policy import Ctx
from kai.taint import TaintTracker

TS = int(datetime.datetime(2026, 10, 7, 9, 59, tzinfo=datetime.UTC).timestamp())
SEARCH = {"quotes": [{"symbol": "HDB", "exchange": "NYQ", "quoteType": "EQUITY", "shortname": "HDFC Bank ADR"},
                     {"symbol": "HDFCBANK.BO", "exchange": "BSE", "quoteType": "EQUITY", "shortname": "HDFC Bank"},
                     {"symbol": "HDFCBANK.NS", "exchange": "NSI", "quoteType": "EQUITY", "shortname": "HDFC Bank"}]}
CHART = {"chart": {"result": [{"meta": {"regularMarketPrice": 1000.5, "chartPreviousClose": 990.0, "currency": "INR",
                                         "regularMarketTime": TS, "longName": "HDFC Bank Limited", "fullExchangeName": "NSE"}}]}}


class FakeGet:
    def __init__(self, search=SEARCH, chart=CHART, fail_hosts=()):
        self.search, self.chart, self.fail, self.calls = search, chart, set(fail_hosts), []

    async def __call__(self, url, params):
        self.calls.append((url, params))
        if any(h in url for h in self.fail):
            raise RuntimeError("down")
        return self.search if "/search" in url else self.chart


@pytest.mark.parametrize("q,want", [("what is todays hdfc stck share price?", "hdfc"), ("price of Reliance", "Reliance"),
                                    ("TCS", "TCS"), ("tata motors share price today", "tata motors")])
def test_name_extraction_drops_filler_and_typos(q, want):
    assert _name_of(q) == want


def test_nothing_left_after_filler_is_a_validation_error():
    with pytest.raises(Validation):
        _name_of("what is the price today?")


async def test_quote_prefers_nse_and_reports_price_change_and_exchange_time():
    g = FakeGet()
    out = await MarketQuote(g).quote("what is todays hdfc stck share price?")
    assert "HDFCBANK.NS" in out.text and "INR 1,000.50" in out.text and "+10.50 (+1.06%)" in out.text
    assert "2026-10-07 15:29 IST" in out.text and "finance.yahoo.com/quote/HDFCBANK.NS" in out.text
    assert out.source == "web" and g.calls[0][1]["q"] == "hdfc"


async def test_falls_back_to_the_second_host():
    g = FakeGet(fail_hosts=("query1",))
    out = await MarketQuote(g).quote("hdfc bank")
    assert "1,000.50" in out.text and any("query2" in c[0] for c in g.calls)


async def test_both_hosts_down_is_a_provider_error_not_a_guess():
    with pytest.raises(ProviderDown):
        await MarketQuote(FakeGet(fail_hosts=("query1", "query2"))).quote("hdfc bank")


async def test_unknown_company_and_missing_price_are_honest_errors():
    with pytest.raises(NoSources):
        await MarketQuote(FakeGet(search={"quotes": []})).quote("no such company name")
    with pytest.raises(NoSources):
        await MarketQuote(FakeGet(chart={"chart": {"result": [{"meta": {}}]}})).quote("hdfc")


async def test_a_bare_symbol_the_search_does_not_list_is_tried_on_nse():
    g = FakeGet(search={"quotes": []})
    out = await MarketQuote(g).quote("TCS")
    assert any("/chart/TCS.NS" in c[0] for c in g.calls) and "1,000.50" in out.text


async def test_registered_tool_runs_through_the_executor_as_untrusted(env):  # noqa: F811
    reg, ex, _ = env
    assert register_market_tools(reg, MarketQuote(FakeGet())) == ["market_quote"]
    tr = TaintTracker()
    res = await ex.execute("market_quote", {"query": "hdfc bank"}, Ctx(user_text="x"), tr)
    assert res.status == "ok" and "1,000.50" in str(res.value) and tr.tainted


@pytest.mark.parametrize("q", ["review tata motors", "please analyse tata motors", "should i buy tata motors", "check tata motors for me"])
def test_intent_words_are_not_part_of_the_company_name(q):
    assert _name_of(q) == "tata motors"


async def test_a_stray_word_does_not_hide_the_company():
    g = FakeGet(search=SEARCH)
    seen = []
    orig = g.__call__

    async def only_when_short(url, params):
        seen.append(params["q"])
        return {"quotes": []} if params["q"] == "kindly hdfc bank" else await orig(url, params)
    out = await MarketQuote(only_when_short).candidates("kindly hdfc bank")
    assert seen[:2] == ["kindly hdfc bank", "hdfc bank"] and out["options"][0]["symbol"] == "HDFCBANK" and not out["exact"]
