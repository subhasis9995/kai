"""PS-16 / S-N6: the report as a chat message (markdown) and as a full page (HTML): complete, escaped, honest when a part is missing."""
import json

from tests.test_stockreview_research import BANK, CO, GOOD, make  # noqa: F401

from kai.stockreview.report import to_html, to_markdown


async def report(company=None, replies=None, **kw):
    r, _ = make(company=company or BANK, replies=replies, **kw)
    return await r.run("hdfc bank")


async def test_html_has_every_section_and_the_year_table_and_verdict():
    h = to_html(await report())
    for needle in ("Data freshness", "Quick health check", "Snapshot", "Business quality", "Fundamentals", "Balance sheet", "Valuation",
                   "Last 2 years", "Management and governance", "Outside forces", "Risks vs catalysts", "Expert verdict", "When to exit",
                   "Stop-loss", "Mar 2026", "class=\"yoy\"", "not licensed investment advice"):
        assert needle in h, needle
    assert "<html" in h and "prefers-color-scheme" in h and "<script" not in h        # self-contained, no scripts at all


async def test_model_text_is_escaped_in_the_page_and_links_cannot_run_code():
    evil = {**GOOD, "snapshot": {"simple": "<script>alert(1)</script>", "bullets": ["<img src=x onerror=alert(2)>"]},
            "timeline": [{"date": "2026-10-01", "event": "x", "effect": "up", "url": "javascript:alert(3)"}]}
    h = to_html(await report(replies=[json.dumps(evil)]))
    assert "<script>alert(1)" not in h and "&lt;script&gt;" in h and "<img src=x" not in h
    assert "javascript:" not in h


async def test_markdown_for_chat_has_verdict_exit_plan_freshness_and_the_report_link():
    md = to_markdown(await report(), report_url="/api/stocks/reviews/abc/report")
    assert "HDFC Bank" in md and ("BUY" in md or "HOLD" in md or "SELL" in md)
    assert "Stop-loss" in md and "Data freshness" in md and "[Open the full report](/api/stocks/reviews/abc/report)" in md
    assert "Mar 2026" in md and "|" in md                                              # a table of year-wise changes


async def test_without_a_verdict_both_say_so_plainly():
    rep = await report(replies=["x", "x", "x", "x"])
    assert rep["verdict"] is None
    md, h = to_markdown(rep), to_html(rep)
    assert "no verdict" in md.lower() and "no verdict" in h.lower()
    assert "Expert verdict" in h and "Stop-loss" in h                                  # the exit levels from the price range still show


async def test_company_page_uses_company_rows():
    h = to_html(await report(company=CO))
    assert "Sales (revenue)" in h and "Cash from operations" in h


async def test_gaps_and_sources_are_listed():
    rep = await report()
    h, md = to_html(rep), to_markdown(rep)
    assert "Not found" in h or "was not found" in h
    assert "https://x.test/a" in h and "Firstpost" in md


async def test_short_markdown_is_a_few_lines_with_the_verdict_exit_levels_and_link():
    rep = await report()
    short = to_markdown(rep, report_url="/api/stocks/reviews/abc/report", short=True)
    assert len(short.splitlines()) <= 8 and rep["name"] in short and "Exit plan" in short and "[Open the full report](/api/stocks/reviews/abc/report)" in short
    assert "Data freshness" not in short and len(short) < len(to_markdown(rep)) / 3
