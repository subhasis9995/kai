"""PV-01, PV-11, PV-18, PV-20, PV-21, PV-25: presenter (sources, shape, rules view, grounding, smart view)."""
import asyncio
import re
from types import SimpleNamespace

from kai import presenter as P

TRAINS = """There are multiple trains from Howrah to Puri, with options ranging from 6 to 55 trains depending on the source. The distance between Howrah Jn and Puri is approximately 500 kilometers. The fastest is the Vande Bharat Express, covering the distance in about 6 hours 50 minutes [2]. Multiple platforms like redBus, RailYatri, Goibibo, and EaseMyTrip offer booking [1][2][3][5][6]. For live schedules refer to the 2026 guide on Indiawiki [4].

Sources:
[1] Howrah to Puri Trains | 55 Trains with Timings, Price and Distance - redBus - https://www.redbus.in/train-tickets/howrah-to-puri-trains
[2] HOWRAH JN (HWH) to PURI (PURI) Trains: Tickets, Fare and ... - RailYatri - https://www.railyatri.in/howrah-jn-to-puri-trains
[3] Howrah To Puri Trains | Book From 30 Trains, Timetable, Fare - https://www.makemytrip.com/railways/howrah-puri-train-tickets.html
[4] Howrah to Puri Train Station: Complete 2026 Guide, Schedules & Tips - http://www.indiawiki.net/howrah-to-puri-train-station-howrah-to-puri-train-station/
[5] Howrah to Puri Trains - Book from 49 Trains - Goibibo - https://www.goibibo.com/trains/howrah-to-puri-trains/
[6] Howrah to Puri Trains | Book From 7 Trains - EaseMyTrip.com - https://www.easemytrip.com/railways/howrah-to-puri-train-tickets/"""

URL = re.compile(r"https?://")


# ------------------------------------------------------------ PV-01 sources
def test_real_trains_reply_sources_are_pulled_out_and_text_has_no_url():
    clean, src = P.extract_sources(TRAINS)
    assert not URL.search(clean)
    assert "Sources:" not in clean
    assert [s["n"] for s in src] == [1, 2, 3, 4, 5, 6]
    assert src[0]["host"] == "redbus.in" and src[0]["url"].startswith("https://www.redbus.in/")
    assert src[0]["title"].startswith("Howrah to Puri Trains")
    assert src[3]["host"] == "indiawiki.net"
    assert "[1][2][3][5][6]" in clean


def test_meta_sources_keep_numbers_and_dedupe_with_text_block():
    meta = [{"n": 1, "title": "A", "url": "https://a.com/x"}, {"n": 2, "title": "B", "url": "https://b.org/"}]
    clean, src = P.extract_sources("Fact [2].\n\nSources:\n[1] A - https://a.com/x\n[2] B - https://b.org/", meta)
    assert clean == "Fact [2]."
    assert [(s["n"], s["host"]) for s in src] == [(1, "a.com"), (2, "b.org")]


def test_bare_url_in_prose_becomes_a_citation():
    clean, src = P.extract_sources("See https://docs.python.org/3/whatsnew/3.13.html for details.")
    assert clean == "See [1] for details."
    assert src[0]["host"] == "docs.python.org"


def test_freshness_source_line_becomes_citation_with_fetch_time():
    clean, src = P.extract_sources("HDFC Bank is at 702.75.\n\n(Source: https://finance.yahoo.com/quote/HDFCBANK.NS, fetched 2026-10-07 15:15 IST)")
    assert not URL.search(clean) and clean.endswith("[1]")
    assert src[0]["fetched"] == "2026-10-07 15:15 IST" and src[0]["host"] == "finance.yahoo.com"


def test_markdown_links_and_code_urls_are_left_alone():
    t = "Read [the docs](https://x.dev/a).\n\n```\ncurl https://api.x.dev/v1\n```"
    clean, src = P.extract_sources(t)
    assert clean == t and src == []


def test_other_source_line_styles():
    clean, src = P.extract_sources("Answer.\n\n**Sources:**\n1. Python.org (https://python.org/downloads/)\n2. [PEP 719](https://peps.python.org/pep-0719/)")
    assert clean == "Answer."
    assert [s["title"] for s in src] == ["Python.org", "PEP 719"]


def test_duplicate_url_shares_one_number_and_cites_are_renumbered():
    clean, src = P.extract_sources("X [1] and Y [3].\n\nSources:\n[1] A - https://a.com\n[2] A again - https://a.com/\n[3] C - https://c.com")
    assert len(src) == 2
    assert clean == "X [1] and Y [3]."


# --------------------------------------------------------------- PV-18 shape
def test_shapes():
    assert P.pick_shape("Hi! How can I help you today?") == "plain"
    assert P.pick_shape("x" * 900, question="tell me a story about a fox") == "prose"
    assert P.pick_shape("Steps:\n1. a\n2. b\n3. c") == "structured"
    assert P.pick_shape("| a | b |\n|---|---|\n| 1 | 2 |") == "structured"
    assert P.pick_shape("On it. I'm browsing for: x", {"browser_run": "r1"}) == "status"
    assert P.pick_shape("Task #3", kind="task") == "status"
    assert P.pick_shape("A long answer " * 60, question="give me just text please") == "plain"
    assert P.pick_shape("Long explanation without lists. " * 30) == "prose"


def test_forced_formats_en_and_bn():
    assert P.forced_format("show it as a table") == "table"
    assert P.forced_format("chart the price") == "chart"
    assert P.forced_format("tcs vs infosys") == "compare"
    assert P.forced_format("একটা গল্প বলো") == "prose"
    assert P.forced_format("what is the weather") is None


# ------------------------------------------------------------- PV-11 rules
DARJ = """# Darjeeling in 3 Days

I've assumed **Kolkata** as your start.

## Getting There
| Mode | Duration | Cost |
|---|---|---|
| Train to NJP | 9-11 hrs | ₹500-₹2,500 |
| Flight to Bagdogra | ~1 hr 15 min | ₹3,500-₹7,000 |

- Best plan: overnight train.
- No airport in Darjeeling.

## Day plan
1. **Day 1:** Mall Road and Chowrasta.
2. **Day 2:** Tiger Hill sunrise.

Note: prices are estimates."""


def test_rules_view_real_itinerary():
    clean, _ = P.extract_sources(DARJ)
    shape = P.pick_shape(clean)
    v = P.rules_view(clean, shape)
    types = [b["type"] for b in v["blocks"]]
    assert "table" in types and "keypoints" in types and "steps" in types
    t = next(b for b in v["blocks"] if b["type"] == "table")
    assert t["columns"] == ["Mode", "Duration", "Cost"] and t["rows"][1][0] == "Flight to Bagdogra"
    s = next(b for b in v["blocks"] if b["type"] == "steps")
    assert s["items"][0] == {"title": "Day 1", "detail": "Mall Road and Chowrasta."}
    assert v["blocks"][-1] == {"type": "callout", "tone": "info", "text": "prices are estimates."}


def test_rules_view_plain_and_status_have_no_view():
    assert P.rules_view("Hi!", "plain") is None
    assert P.rules_view("On it.", "status") is None


def test_prose_is_never_split_into_points():
    story = "# The Fox\n\nOnce upon a time a fox lived by the river.\n\n- it was clever\n- it was quick\n\nThe end."
    v = P.rules_view(story, "prose")
    assert [b["type"] for b in v["blocks"]] == ["prose"]
    assert v["blocks"][0]["title"] == "The Fox"
    assert "- it was clever" in v["blocks"][0]["sections"][0]["text"]


def test_notes_and_failures_become_callouts():
    v = P.rules_view("Sorry, something failed: timeout\n\n1. retry\n2. wait", "structured", notes=["answered from cache"])
    assert v["blocks"][0] == {"type": "callout", "tone": "error", "text": "Sorry, something failed: timeout"}
    assert v["blocks"][-1]["text"] == "answered from cache"


def test_code_and_mermaid_and_math():
    v = P.rules_view("Run:\n\n```bash\npip install x\n```\n\n```mermaid\ngraph TD; A-->B\n```\n\n$$E=mc^2$$", "structured")
    assert [b["type"] for b in v["blocks"]] == ["markdown", "code", "diagram", "math"]
    assert v["blocks"][1]["lang"] == "bash"


def test_present_end_to_end_on_trains():
    clean, meta = P.present(TRAINS, {"tier": "web"}, question="howrah to puri trains")
    assert not URL.search(clean)
    assert len(meta["sources"]) == 6 and meta["shape"] in ("prose", "mixed")


def test_present_never_raises(monkeypatch):
    monkeypatch.setattr(P, "pick_shape", lambda *a, **k: 1 / 0)
    assert P.present("x https://a.com", {}) == ("x https://a.com", {})


# ---------------------------------------------------------- PV-21 grounding
def test_grounded_numbers():
    corpus = "Price ₹1,642.30 up 2.5% on 07 Oct; volume ১২০০"
    assert P.grounded({"type": "headline", "text": "₹1642.30", "value": "1,642.30"}, corpus)
    assert P.grounded({"type": "stats", "items": [{"label": "vol", "value": "1200"}]}, corpus)
    assert not P.grounded({"type": "headline", "text": "₹1,700"}, corpus)


def test_chart_needs_three_grounded_values():
    c = "Revenue 10, 20, 30 crore"
    ok = {"type": "chart", "kind": "bar", "labels": ["a", "b", "c"], "series": [{"name": "r", "values": [10, 20, 30]}]}
    assert P.grounded(ok, c)
    bad = {**ok, "series": [{"name": "r", "values": [10, 20, 99]}]}
    assert not P.grounded(bad, c)


# --------------------------------------------------------- PV-20 smart view
def _ask(*outs):
    calls = []

    async def ask(kind, prompt, **kw):
        calls.append((kind, kw))
        return SimpleNamespace(text=outs[min(len(calls) - 1, len(outs) - 1)])
    ask.calls = calls
    return ask


ANS = "TCS revenue grew from 10 in 2023 to 20 in 2024 to 30 thousand crore in 2025, over three years. Infosys is smaller. Both are IT firms with strong cash."


def test_smart_view_keeps_grounded_blocks_and_is_metered_as_local_present():
    out = ('{"shape":"mixed","blocks":[{"type":"headline","text":"TCS revenue grew from 10 to 30 thousand crore"},'
           '{"type":"chart","kind":"line","labels":["2023","2024","2025"],"series":[{"name":"TCS","values":[10,20,30]}]},'
           '{"type":"markdown","text":"Infosys is smaller. Both are IT firms with strong cash over three years."}]}')
    ask = _ask(out)
    v = asyncio.run(P.smart_view(ask, "tcs revenue trend", ANS, "mixed"))
    assert v["by"] == "local" and [b["type"] for b in v["blocks"]] == ["headline", "chart", "markdown"]
    assert ask.calls[0] == ("present", {"tier": "local", "feature": "present", "ref": ":0", "fallback": False})


def test_smart_view_drops_invented_numbers():
    out = ('{"blocks":[{"type":"stats","items":[{"label":"Revenue","value":"45"}]},'
           '{"type":"markdown","text":"TCS revenue grew from 10 in 2023 to 20 in 2024 to 30 thousand crore in 2025, over three years. Infosys is smaller. Both are IT firms with strong cash."}]}')
    assert asyncio.run(P.smart_view(_ask(out), "q", ANS, "mixed")) is None   # only markdown left -> keep rules view


def test_smart_view_retries_once_then_gives_up():
    ask = _ask("not json", "still not")
    assert asyncio.run(P.smart_view(ask, "q", ANS, "mixed")) is None
    assert len(ask.calls) == 2


def test_smart_view_rejects_layout_that_drops_the_answer():
    out = '{"blocks":[{"type":"headline","text":"TCS grew"},{"type":"keypoints","items":["IT firms"]}]}'
    assert asyncio.run(P.smart_view(_ask(out), "q", ANS, "mixed")) is None


def test_smart_view_provider_error_is_quiet():
    async def ask(*a, **k):
        raise RuntimeError("ollama down")
    assert asyncio.run(P.smart_view(ask, "q", ANS, "mixed")) is None


def test_wants_smart():
    assert not P.wants_smart("hi", "plain")
    assert not P.wants_smart("x" * 2000, "prose")
    assert P.wants_smart("x" * 700, "mixed")
    assert P.wants_smart("short", "structured", question="as a table")


def test_smart_view_must_add_something_over_the_rules_view():
    table = '{"type":"table","columns":["a","b"],"rows":[["TCS revenue grew from 10 in 2023 to 20 in 2024 to 30 thousand crore in 2025, over three years.","Infosys is smaller. Both are IT firms with strong cash."]]}'
    base = {"blocks": [{"type": "headline", "text": "x"}, {"type": "table", "columns": ["a"], "rows": [["b"]]}]}
    assert asyncio.run(P.smart_view(_ask('{"blocks":[' + table + ']}'), "q", ANS, "mixed", baseline=base)) is None
    assert asyncio.run(P.smart_view(_ask('{"blocks":[' + table + ']}'), "q", ANS, "mixed", baseline={"blocks": []}))["by"] == "local"


GDP = """India's GDP growth rate for the last 5 years is as follows:
- 2023: 7.21% [4]
- 2024: 7.10% [4]
- 2025: 7.57% [4]
- 2026: 6.06% [4]"""


def test_rules_add_a_chart_for_a_number_series():
    v = P.rules_view(GDP, "structured")
    chart = next(b for b in v["blocks"] if b["type"] == "chart")
    assert chart["kind"] == "line" and chart["labels"] == ["2023", "2024", "2025", "2026"]
    assert chart["series"][0]["values"] == [7.21, 7.10, 7.57, 6.06] and chart["unit"] == "%"
    assert P.grounded(chart, GDP)
    assert [b["type"] for b in v["blocks"]] == ["markdown", "chart", "keypoints"]   # "... as follows:" is a lead-in, not a headline


def test_series_chart_needs_one_unit_and_three_points():
    assert P.series_chart(["A: 10%", "B: ₹20"]) is None
    assert P.series_chart(["A: 10%", "B: ₹20", "C: 5%"]) is None
    assert P.series_chart(["TCS: ₹3,100", "Infosys: ₹1,500", "Wipro: ₹250"])["kind"] == "bar"
    assert P.series_chart(["Book on IRCTC", "Board at 6", "Reach Puri"]) is None


def test_tool_name_source_is_not_a_citation():
    text, srcs = P.extract_sources("No data.\n\n(Source: web_search, fetched 2026-10-08 16:45 IST)",
                                           [{"n": 1, "title": "web_search", "url": "web_search"}])
    assert srcs == [] and "[1]" not in text and "fetched 2026-10-08 16:45 IST" in text
