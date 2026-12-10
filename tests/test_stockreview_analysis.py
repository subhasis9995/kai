"""PS-13 / S-N3: year-wise % table, plain indicators, scores and the BUY/HOLD/SELL rules - deterministic, on real saved pages."""
from pathlib import Path

import pytest

from kai.stockreview.analysis import auto_scores, exit_plan, health, verdict, yoy_table
from kai.stockreview.screener import parse_company, parse_peers

FX = Path(__file__).parent / "fixtures"
CO = parse_company((FX / "screener_reliance.html").read_text(encoding="utf8"))
BANK = parse_company((FX / "screener_hdfcbank.html").read_text(encoding="utf8"))
PEERS = parse_peers((FX / "screener_peers_hdfcbank.html").read_text(encoding="utf8"))


def row(t, label):
    return next(r for r in t["rows"] if r["label"].startswith(label))


def test_company_table_has_six_years_and_correct_percentages():
    t = yoy_table(CO)
    assert t["periods"] == ["Mar 2021", "Mar 2022", "Mar 2023", "Mar 2024", "Mar 2025", "Mar 2026"] and t["kind"] == "company"
    sales = row(t, "Sales")
    assert sales["cells"][-1]["pct"] == pytest.approx(9.65, abs=0.05)         # 10,55,780 vs 9,62,820
    assert sales["cells"][0]["pct"] < 0                                         # the Covid year fell
    assert sales["total"]["pct"] == pytest.approx(77.0, abs=1.0)                # FY20 -> FY26
    assert {c["cls"] for c in sales["cells"]} <= {"good", "warn", "bad", "neu"}


def test_costs_are_judged_against_sales_and_debt_against_profit():
    t = yoy_table(CO)
    cost = row(t, "Total cost")
    # FY26: cost +10.0% vs sales +9.65% -> costs outgrew sales -> not good
    assert cost["cells"][-1]["cls"] in ("warn", "bad")
    # FY25: cost +8.2% vs sales +7.1% -> bad
    assert cost["cells"][-2]["cls"] == "bad"
    debt = row(t, "Debt")
    assert debt["cells"][2]["cls"] == "bad"                                    # FY23 debt +41% while operating profit +31%


def test_margin_row_is_in_points_not_percent():
    m = row(yoy_table(CO), "Profit margin")
    assert m["unit"] == "pt" and abs(m["cells"][-1]["pct"]) < 3


def test_bank_table_uses_bank_rows_and_marks_the_merger_year_neutral():
    t = yoy_table(BANK)
    assert t["kind"] == "bank"
    labels = [r["label"] for r in t["rows"]]
    assert any("Interest paid" in x for x in labels) and any("deposits" in x.lower() for x in labels)
    rev = row(t, "Revenue")
    fy24 = rev["cells"][t["periods"].index("Mar 2024")]
    assert fy24["cls"] == "neu" and fy24["pct"] > 40                            # HDFC Ltd merged in July 2023
    assert rev["cells"][-1]["cls"] != "neu"


def test_a_short_history_gives_fewer_columns_not_a_crash():
    short = {**CO, "annual": {**CO["annual"], "periods": CO["annual"]["periods"][-3:],
                                "profit_loss": {k: v[-3:] for k, v in CO["annual"]["profit_loss"].items()},
                                "balance_sheet": {k: v[-3:] for k, v in CO["annual"]["balance_sheet"].items()},
                                "cash_flow": {k: v[-3:] for k, v in CO["annual"]["cash_flow"].items()},
                                "bs_periods": CO["annual"]["bs_periods"][-3:], "cf_periods": CO["annual"]["cf_periods"][-3:]}}
    assert len(yoy_table(short)["periods"]) == 2


def test_health_indicators_are_words_with_a_plain_sentence():
    items = health(CO, PEERS)
    keys = {i["key"] for i in items}
    assert {"sales", "profit", "cash", "debt", "returns", "price"} <= keys
    assert all(i["word"] in ("Strong", "OK", "Weak") and i["cls"] in ("good", "warn", "bad") and i["text"] for i in items)
    assert next(i for i in items if i["key"] == "returns")["word"] == "Weak"    # ROE 8.9%, ROCE 10.3%
    assert "badloans" not in {i["key"] for i in health(BANK, PEERS)}            # Screener hides NPA from anonymous visitors: no guess
    bank = {i["key"]: i for i in health(BANK, PEERS, extra={"gross_npa_pct": 1.17, "net_npa_pct": 0.4})}
    assert bank["badloans"]["word"] == "Strong" and "1.17" in bank["badloans"]["text"]


def test_auto_scores_are_bounded_and_sensible():
    s = auto_scores(CO, PEERS)
    assert set(s) == {"growth", "balance", "valuation"} and all(0 <= v <= 10 for v in s.values())
    assert s["balance"] >= 6                                                    # comfortable debt, strong cash flow
    b = auto_scores(BANK, PEERS)
    assert b["valuation"] >= 6                                                  # HDFC P/E below its peers' median


@pytest.mark.parametrize("scores,want", [
    (dict(quality=8, growth=7, balance=7, valuation=8, management=7, outside=6), "BUY"),
    (dict(quality=8, growth=7, balance=7, valuation=8, management=4, outside=4), "HOLD"),   # total 6.8, governance gate
    (dict(quality=9, growth=8, balance=8, valuation=5, management=8, outside=6), "HOLD"),   # valuation gate (needs 6)
    (dict(quality=9, growth=9, balance=9, valuation=9, management=9, outside=3), "HOLD"),   # outside forces gate (needs 4)
    (dict(quality=4, growth=3, balance=5, valuation=5, management=5, outside=5), "SELL"),
    (dict(quality=9, growth=9, balance=9, valuation=9, management=3, outside=9), "SELL"),   # governance <= 3 override
    (dict(quality=9, growth=9, balance=3, valuation=9, management=9, outside=9), "SELL"),   # distress override
    (dict(quality=9, growth=3, balance=7, valuation=3, management=8, outside=8), "SELL"),   # dear and not growing
])
def test_verdict_follows_the_rubric(scores, want):
    assert verdict(scores)["verdict"] == want


def test_verdict_explains_which_gate_stopped_a_buy():
    v = verdict(dict(quality=9, growth=8, balance=8, valuation=5, management=8, outside=6))
    assert v["verdict"] == "HOLD" and v["score"] >= 7.0 and "valuation" in " ".join(v["notes"]).lower()


def test_verdict_total_is_the_weighted_average():
    v = verdict(dict(quality=8, growth=6, balance=7, valuation=6.5, management=7, outside=4))
    assert v["score"] == 6.6 and v["verdict"] == "HOLD"                          # the Reliance dry run


def test_exit_plan_levels_come_from_the_price_range():
    stats = {"last": 705.0, "low_52w": 682.0, "high_2y": 1020.0, "high_52w": 1020.0}
    p = exit_plan(stats)
    assert p["stop_loss"] < stats["low_52w"] < stats["last"] and p["stop_loss"] % 5 == 0
    assert p["book_profit_low"] < p["book_profit_high"] <= stats["high_2y"]
    assert p["buy_below"] < stats["last"]


def test_peers_must_be_like_for_like_or_there_is_no_comparison():
    from kai.stockreview.analysis import peer_pe_median, usable_peers
    co = {"name": "Reliance Industries Ltd", "ratios": {"Market Cap": "₹ 16,32,984 Cr."}}
    peers = [{"name": "Reliance Industries", "pe": 21.8, "mcap": 1632983.0}, {"name": "I O C L", "pe": 5.5, "mcap": 183785.0},
             {"name": "Median: 8 Co.", "pe": 9.9, "mcap": 52579.0}, {"name": "Rajasthan Securities", "pe": 6.8, "mcap": 455.0},
             {"name": "B P C L", "pe": 8.3, "mcap": 128785.0}]
    assert usable_peers(co, peers) == []                                 # only two real peers left: not enough to compare
    assert peer_pe_median(co, peers) is None
    bank = {"name": "HDFC Bank Ltd", "ratios": {"Market Cap": "₹ 10,85,449 Cr."}}
    got = usable_peers(bank, PEERS)
    assert {p["name"] for p in got} >= {"ICICI Bank", "Kotak Mah. Bank", "Axis Bank"} and all(not p["name"].startswith("Median") for p in got)


def test_without_peers_valuation_falls_back_to_a_pe_band_and_says_it_is_low_confidence():
    s = auto_scores(CO, [])
    assert s["valuation"] == 5.5                                         # P/E 21.8 sits in the 15-22 band
    price = next(i for i in health(CO, []) if i["key"] == "price")
    assert "low confidence" in price["text"]


def test_exit_profit_zone_is_capped_when_the_old_high_is_far_above_the_price():
    p = exit_plan({"last": 2080.0, "low_52w": 2000.0, "high_2y": 4475.0, "high_52w": 4100.0})
    assert p["book_profit_high"] <= 2080 * 1.5 and p["book_profit_low"] < p["book_profit_high"]
    near = exit_plan({"last": 705.0, "low_52w": 682.0, "high_2y": 1020.0, "high_52w": 1020.0})
    assert near["book_profit_high"] == 1020 and near["book_profit_low"] == 920                   # unchanged when the high is within reach
