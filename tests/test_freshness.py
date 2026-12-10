"""PF-01/02/10: date anchor, freshness classifier, fetch detection, reviewer-prose guard."""
import datetime

import pytest

from kai import freshness as f

BAD = ("The query asks for the current HDFC Bank share price. As of the current date (2024), HDFC Bank is listed. "
       "The response must be revised to reflect only current, factual, and plausible information.")


def test_today_line_has_real_date_and_ist():
    n = datetime.datetime(2026, 10, 7, 7, 0, tzinfo=datetime.UTC)
    line = f.today_line(n)
    assert "2026-10-07" in line and "Wednesday" in line and "12:30 IST" in line and "fetch" in line


@pytest.mark.parametrize("goal,want", [
    ("what is todays hdfc stck share price?", "live"), ("usd inr exchange rate", "live"), ("nifty now", "live"),
    ("weather in Kolkata", "live"), ("aaj sona er daam koto", "live"), ("আজ সোনার দাম", "live"),
    ("latest news on Reliance", "recent"), ("who is the CEO of Tata Motors", "recent"),
    ("results of the match yesterday", "recent"),
    ("hi", "stable"), ("explain recursion", "stable"), ("where do I live", "stable"), ("write a poem", "stable"),
    ("rate this code", "stable"), ("what is the capital of France", "stable"),
])
def test_classify_rules(goal, want):
    assert f.classify(goal) == want


def test_classify_asks_only_when_ambiguous_and_rules_say_stable():
    calls = []
    ask = lambda g: calls.append(g) or "live"  # noqa: E731
    assert f.classify("how much is a litre of amul milk", ask) == "live"
    assert f.classify("explain recursion", ask) == "stable" and len(calls) == 1
    assert f.classify("price of x", ask) == "live" and len(calls) == 1   # rules answered, no model call


def test_classify_survives_a_broken_ask():
    def boom(_):
        raise RuntimeError("x")
    assert f.classify("how many moons does mars have", boom) == "stable"


def test_fetches_ignores_errors_and_non_fetch_tools():
    h = ["ACTION web_search {}", "RESULT ERROR: boom", "ACTION recall_memory {}", "RESULT likes tea",
         "ACTION web_search {}", "RESULT [1] x (https://a.example/q) - 1,000", "ACTION scratch_note {}", "RESULT hi"]
    assert f.fetched(h) is True
    assert [t for t, _ in f.fetches(h)] == ["web_search"]
    assert f.fetched(h[:4]) is False and f.fetched([]) is False


def test_source_line_names_url_and_time():
    h = ["ACTION market_quote {}", "RESULT HDFCBANK 1,000 INR https://finance.yahoo.com/quote/HDFCBANK.NS"]
    line = f.source_line(h, datetime.datetime(2026, 10, 7, 7, 0, tzinfo=datetime.UTC))
    assert "https://finance.yahoo.com/quote/HDFCBANK.NS" in line and "2026-10-07 12:30 IST" in line


def test_reviewer_prose_and_stale_year_are_detected():
    assert f.looks_like_review(BAD)
    assert f.looks_like_review("As of the current date (2024) it is 700", datetime.date(2026, 10, 7))
    assert not f.looks_like_review("HDFC Bank is Rs 1,000 as of 14:30 IST today.", datetime.date(2026, 10, 7))
    assert not f.looks_like_review("a safer answer")


def test_cited():
    assert f.cited("price 5 (Source: x)") and f.cited("see https://a.b/c") and not f.cited("price 5")


def test_source_line_never_cites_a_tool_name():
    """chat c6ab9104553a: "(Source: web_search, ...)" became a dead [1] chip."""
    h = ["ACTION web_search {}", "RESULT no links here, just text"]
    line = f.source_line(h, datetime.datetime(2026, 10, 7, 7, 0, tzinfo=datetime.UTC))
    assert "Source:" not in line and "web search" in line and "2026-10-07 12:30 IST" in line
    h2 = ["ACTION web_search {}", "RESULT [1] x (https://a.example/q)", "ACTION fetch_page {}", "RESULT page text"]
    assert "https://a.example/q" in f.source_line(h2)
