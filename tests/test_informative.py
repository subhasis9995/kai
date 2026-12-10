"""Chat 4d3a145d2e45 (2026-10-08): "howrah to puri trains" got booking advice instead of trains, times and durations.
Causes: only the first 2500/1200 characters of each page (menus) reached the model, only 3 pages were read, the
prompt said "be concise". Fixed by focused page excerpts, 5 pages, specific prompts and a vague-answer retry."""
import asyncio

from kai import ladder as L
from kai import prompts
from kai.tools import focus_excerpt

MENU = "\n".join(f"Menu item {i} Login Offers Download app" for i in range(80))
TABLE = ("Train name and number\nStarting station\nDuration\n12821 - DHAULI EXP\nRuns on MTWTFSS\n09:10 AM\nHWH\n9h 5m\n407 KM\n06:15 PM\nPURI\n"
         "22895 - VANDE BHARAT EXP\n06:10 AM\nHWH\n6h 40m\n407 KM\n12:50 PM\nPURI\nStarting from ₹1265\n"
         "18409 - JAGANNATH EXP\n06:55 PM\nSHM\n9h 40m\n04:35 AM\nPURI\nStarting from ₹295")
FOOTER = "\n".join(f"About us careers press link {i}" for i in range(80))
PAGE = "Howrah to Puri Trains\n" + MENU + "\n" + TABLE + "\n" + FOOTER


def test_focus_excerpt_keeps_the_timetable_not_the_menu():
    out = focus_excerpt(PAGE, ["howrah to puri trains"], 1200)
    assert len(out) <= 1200
    assert out.startswith("Howrah to Puri Trains")
    for must in ("12821 - DHAULI EXP", "22895 - VANDE BHARAT EXP", "6h 40m", "₹1265"):
        assert must in out
    assert "careers press link 79" not in out


def test_focus_excerpt_short_text_unchanged():
    assert focus_excerpt("short page", "q", 100) == "short page"


VAGUE = ("There are multiple trains from Howrah to Puri, with up to 55 trains [2]. The fastest is the Vande Bharat Express [1]. "
         "You can book tickets on RailYatri, redBus or Goibibo [1][2].")
SPECIFIC = ("About 6 direct trains run daily from Howrah to Puri; fastest is Vande Bharat (6h 40m) [4].\n\n| Train | Departs | Duration |\n|---|---|---|\n"
            "| 22895 Vande Bharat | 06:10 | 6h 40m |\n| 12821 Dhauli | 09:10 | 9h 5m |\n| 18409 Jagannath | 18:55 | 9h 40m |")


def test_vague_detects_list_question_without_list():
    assert L.vague("howrah to puri trains", VAGUE, TABLE)
    assert not L.vague("howrah to puri trains", SPECIFIC, TABLE)
    assert not L.vague("why is the sky blue", VAGUE, TABLE)          # not a list question
    assert not L.vague("howrah to puri trains", VAGUE, "no facts here")   # evidence has nothing better


def test_prompts_ask_for_specifics():
    for name in ("web_answer", "answer", "expert"):
        t = prompts.load(name, caveman=False).lower()
        assert "table" in t and "generic advice" in t


def test_ladder_retries_a_vague_list_answer_and_keeps_the_specific_one(tmp_path):
    from kai.errors import Result
    from test_ladder import A, Q, W, mk, run
    ev = [{"title": "Goibibo", "url": "https://www.goibibo.com/trains/howrah-to-puri-trains/", "snippet": "s", "text": TABLE}]
    lad = mk(tmp_path, {"assess": [A("some trains", 0.5, web=True)], "query_writer": [Q],
                        "web_answer": [W(VAGUE, 0.9), W(SPECIFIC, 0.85)]}, evidence=Result.success(ev))
    _, ans = asyncio.run(run(lad, "howrah to puri trains"))
    assert ans.text == SPECIFIC and ans.tier == "web"
    assert "too general" in lad.llm.prompts["web_answer"][1]
    assert "answer too general; asked again for the specifics" in ans.steps


def test_ladder_escalates_when_still_vague(tmp_path):
    from kai.errors import Result
    from test_ladder import A, Q, W, mk, run
    ev = [{"title": "Goibibo", "url": "https://www.goibibo.com/trains/howrah-to-puri-trains/", "snippet": "s", "text": TABLE}]
    lad = mk(tmp_path, {"assess": [A("some trains", 0.5, web=True)], "query_writer": [Q],
                        "web_answer": [W(VAGUE, 0.9), W(VAGUE, 0.9)], "expert": [SPECIFIC]}, evidence=Result.success(ev))
    _, ans = asyncio.run(run(lad, "howrah to puri trains"))
    assert ans.tier == "claude" and ans.text == SPECIFIC


def test_off_route_answer_is_caught():
    purulia = "About 5 daily trains run from Howrah to Purulia; the fastest is Vande Bharat [2].\n\n| Train | Departs |\n|---|---|\n| a | 1 |\n| b | 2 |\n| c | 3 |\n| d | 4 |"
    assert L.off_route("howrah to puri trains", purulia)
    assert L.vague("howrah to puri trains", purulia, "")
    assert not L.off_route("howrah to puri trains", SPECIFIC)
    assert not L.off_route("how to cook rice", "Boil water.")
    assert not L.off_route("what is photosynthesis", "x")


def test_original_question_is_always_searched(tmp_path):
    import json

    from test_ladder import A, W, mk, run
    lad = mk(tmp_path, {"assess": [A("x", 0.5, web=True)], "query_writer": [json.dumps({"queries": ["Howrah to Purulia trains", "Purulia timetable"]})],
                        "web_answer": [W("Answer [1].", 0.9)]})
    asyncio.run(run(lad, "what is the price of gold"))
    assert lad.ev_calls[0][0] == "what is the price of gold" and len(lad.ev_calls[0]) == 3


def test_table_sanity():
    assert L.table_sane(SPECIFIC)
    assert not L.table_sane(SPECIFIC + "\n| 99999 X | 18:55 | 28:35 |")              # impossible time
    assert not L.table_sane(SPECIFIC + "\n| 22895 Vande Bharat | 06:10 | 6h 40m |")  # duplicate row
    many = SPECIFIC + "".join(f"\n| {i} T | 01:00 | 1h |" for i in range(20))
    assert not L.table_sane(many)
    assert L.vague("howrah to puri trains", SPECIFIC + "\n| 99999 X | 18:55 | 28:35 |", "")


def _table(*rows):
    return "x\n\n| Train | A | B |\n|---|---|---|\n" + "\n".join(f"| {r[0]} | {r[1]} | {r[2]} |" for r in rows)


def test_copied_column_is_not_sane():
    assert not L.table_sane(_table(("A", "06:10", "06:10"), ("B", "09:10", "09:10"), ("C", "14:15", "14:15")))   # arrival = departure
    assert L.table_sane(_table(("A", "06:10", "12:50"), ("B", "09:10", "18:15"), ("C", "14:15", "22:10")))
    assert L.table_sane(_table(("A", "-", "-"), ("B", "-", "-")))




def test_table_sane_catches_a_copied_time_with_a_note_added():
    """Live run: Arrives = '06:10 (+6h50m)' under Departs = '06:10' in every row."""
    from kai import ladder
    bad = ("| Train | Departs | Arrives |\n|---|---|---|\n| 22895 Vande Bharat | 06:10 | 06:10 (+6h50m) |\n| 12821 Dhauli | 09:10 | 09:10 (+9h5m) |\n"
           "| 12277 Shatabdi | 14:15 | 14:15 (+7h55m) |")
    good = bad.replace("06:10 (+6h50m)", "13:00").replace("09:10 (+9h5m)", "18:15").replace("14:15 (+7h55m)", "22:10")
    assert not ladder.table_sane(bad) and ladder.table_sane(good)
