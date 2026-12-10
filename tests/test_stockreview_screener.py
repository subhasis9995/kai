"""PS-11 / S-N1: Screener.in page -> structured numbers (offline, on real saved pages)."""
from pathlib import Path

import pytest

from kai.stockreview.screener import fetch_company, num, parse_company, parse_peers

FX = Path(__file__).parent / "fixtures"
BANK = (FX / "screener_hdfcbank.html").read_text(encoding="utf8")
CO = (FX / "screener_reliance.html").read_text(encoding="utf8")
PEERS = (FX / "screener_peers_hdfcbank.html").read_text(encoding="utf8")


@pytest.mark.parametrize("raw,want", [("1,055,780", 1055780.0), ("-40,511", -40511.0), ("14%", 14.0), ("₹ 703", 703.0), ("", None),
                                      ("—", None), ("21.9", 21.9), ("1,020 / 682", 1020.0), (None, None)])
def test_num_reads_indian_formatted_numbers(raw, want):
    assert num(raw) == want


def test_company_basics_and_ratios():
    c = parse_company(BANK)
    assert c["name"] == "HDFC Bank Ltd"
    assert "bank" in c["about"].lower()
    assert num(c["ratios"]["Stock P/E"]) > 0 and num(c["ratios"]["ROE"]) > 0
    assert c["pros"] and all(isinstance(p, str) for p in c["pros"])


def test_a_bank_is_recognised_and_a_company_is_not():
    assert parse_company(BANK)["kind"] == "bank"
    assert parse_company(CO)["kind"] == "company"


def test_annual_series_are_aligned_with_periods_and_ttm_is_kept_apart():
    c = parse_company(CO)
    a = c["annual"]
    assert a["periods"][0].startswith("Mar ") and "TTM" not in a["periods"]
    pl = a["profit_loss"]
    assert {"Sales", "Expenses", "Operating Profit", "Net Profit", "EPS in Rs"} <= set(pl)
    assert all(len(v) == len(a["periods"]) for v in pl.values())
    assert pl["Sales"][-1] > pl["Sales"][0] > 0
    assert a["ttm"]["Sales"] > 0
    assert "Borrowings" in a["balance_sheet"] and "Cash from Operating Activity" in a["cash_flow"]


def test_bank_rows_use_the_bank_names():
    pl = parse_company(BANK)["annual"]["profit_loss"]
    assert {"Revenue", "Interest", "Net Profit"} <= set(pl) and "Financing Profit" in pl
    assert "Deposits" in parse_company(BANK)["annual"]["balance_sheet"]


def test_quarters_and_shareholding():
    c = parse_company(BANK)
    q = c["quarters"]
    assert len(q["periods"]) >= 4 and len(q["rows"]["Net Profit"]) == len(q["periods"])
    s = c["shareholding"]
    assert {"FIIs", "DIIs"} <= set(s["rows"]) and len(s["rows"]["FIIs"]) == len(s["periods"])


def test_peers_table():
    rows = parse_peers(PEERS)
    assert rows[0]["name"] == "HDFC Bank" and rows[0]["pe"] > 0
    assert any(r["name"].startswith("ICICI") for r in rows)
    assert all({"name", "cmp", "pe", "mcap", "roce"} <= set(r) for r in rows)


async def test_fetch_tries_consolidated_then_standalone_and_loads_peers():
    calls = []

    async def get(url, headers=None):
        calls.append(url)
        if url.endswith("/consolidated/"):
            return 404, ""
        if "/api/company/" in url:
            return 200, PEERS
        return 200, BANK.replace('<h1>', '<div id="company-info" data-warehouse-id="6596237"></div><h1>', 1)

    c = await fetch_company("hdfcbank", get=get)
    assert c["symbol"] == "HDFCBANK" and c["consolidated"] is False and c["peers"]
    assert calls[0].endswith("/HDFCBANK/consolidated/") and calls[1].endswith("/HDFCBANK/")


async def test_fetch_failure_is_a_typed_provider_error_not_a_crash():
    from kai.errors import ProviderDown

    async def get(url, headers=None):
        return 500, ""

    with pytest.raises(ProviderDown):
        await fetch_company("TCS", get=get)
