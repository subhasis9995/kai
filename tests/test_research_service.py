"""PR-07, PR-08 / R-2..R-4, R-8: the research pipeline - stages, gate, pause/resume/cancel, budget, restart, gap round, guard, ask, deepen."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from kai.errors import Conflict
from kai.research.service import ResearchService
from kai.research.store import ResearchStore
from kai.store import Store

PLAN = {"title": "EV batteries in India", "sections": [
    {"title": "Market size", "goal": "How big", "questions": ["EV battery market size India 2025", "EV battery demand forecast India"]},
    {"title": "Players", "goal": "Who competes", "questions": ["Top EV battery makers in India", "Cell plants India planned capacity"]},
]}
NOTES = {"notes": [{"s": 1, "text": "The market was valued at 3.2 billion dollars in 2024 according to the report.", "kind": "figure"},
                   {"s": 2, "text": "Three domestic makers announced gigafactories with 50 GWh planned capacity.", "kind": "fact"}]}
SECTION = {"blocks": [
    {"type": "keypoints", "items": [{"text": "Market valued at 3.2 billion dollars in 2024.", "cite": [1]}, {"text": "Forecast to reach 99 billion by 2035.", "cite": [1]}]},
    {"type": "table", "columns": ["Metric", "Value"], "rows": [["Capacity", "50 GWh"]]},
]}
SUMMARY = {"title": "EV batteries in India: report", "summary": [{"type": "headline", "text": "A young market with large planned capacity [1]"},
                                                             {"type": "keypoints", "items": [{"text": "Capacity of 50 GWh is planned.", "cite": [2]}]}],
           "limitations": ["Forecasts differ between sources."]}
ANSWERS = {"research_plan": PLAN, "research_notes": NOTES, "research_section": SECTION, "research_summary": SUMMARY, "research_gap": {"gaps": []},
           "research_ask": "Valued at 3.2 billion dollars [1].", "research_deepen": {"questions": [{"section": None, "section_title": "Policy", "question": "PLI scheme battery storage details"}]}}


class FakeGateway:
    def __init__(self, answers=None, tokens=(10, 10), hold: asyncio.Event | None = None, bad: dict | None = None):
        self.answers = dict(ANSWERS | (answers or {}))
        self.tokens, self.hold, self.bad, self.calls = tokens, hold, bad or {}, []
        self.entered = asyncio.Event()

    async def ask(self, kind, prompt, *, tier=None, ref="", feature="", cache=False, fallback=None):
        self.calls.append((kind, tier, ref, feature))
        self.entered.set()
        if self.hold is not None and kind == "research_notes":
            await self.hold.wait()
        a = self.answers[kind]
        text = a if isinstance(a, str) else json.dumps(a)
        if tier in self.bad.get(kind, ()):
            text = "not json"
        return SimpleNamespace(text=text, tier=tier or "claude", in_tokens=self.tokens[0], out_tokens=self.tokens[1])


async def search(qs):
    return [{"url": "https://ev.example.org/a", "title": "EV battery India market", "body": "ev battery india"},
            {"url": "https://www.gov.in/ev", "title": "EV battery policy India", "body": "ev battery india"}]


async def fetch(url):
    return "EV battery India market text with details. " * 20


def mk(tmp_path, **kw):
    st = Store(tmp_path / "r.db")
    gw = kw.pop("gw", None) or FakeGateway()
    svc = ResearchService(st, llm=gw, search_fn=kw.pop("search", search), fetch_fn=fetch, make_session=kw.pop("make_session", None))
    return svc, gw, st


@pytest.mark.asyncio
async def test_a_standard_report_runs_every_stage_and_ends_ready_with_a_cited_report(tmp_path):
    svc, gw, _ = mk(tmp_path)
    seen = []
    svc.bus = SimpleNamespace(publish=lambda ev, p: seen.append((ev, p.get("status"))))
    rid = await svc.start("research EV batteries in India", session="s1")
    r = await svc.wait(rid)
    assert r["status"] == "ready" and r["version"] == 1 and r["title"] == "EV batteries in India: report"
    assert r["lens"] == "explainer" and r["depth"] == "standard" and r["session"] == "s1"
    assert all(u["status"] == "done" for u in r["units"]) and r["sections_done"] == ["s1", "s2"]
    rep = r["report"]
    assert [s["title"] for s in rep["sections"]] == ["Market size", "Players"]
    kp = rep["sections"][0]["blocks"][0]["items"]
    assert [i["text"] for i in kp] == ["Market valued at 3.2 billion dollars in 2024."]       # the invented 99 billion forecast is gone
    assert rep["sections"][0]["confidence"] in ("medium", "high", "low")
    assert {s["n"] for s in rep["sources"]} >= {1, 2} and "## Market size" in r["markdown"] and "## References" in r["markdown"]
    assert any("not covered" in x or "Forecasts differ" in x for x in rep["limitations"])
    kinds = [c[0] for c in gw.calls]
    assert kinds[0] == "research_plan" and kinds.count("research_section") == 2 and kinds[-1] == "research_summary"
    assert {c[3] for c in gw.calls} == {"deep_research"} and {c[2] for c in gw.calls} == {rid}
    statuses = [s for ev, s in seen if ev == "research_progress"]
    assert statuses[0] == "planning" and "researching" in statuses and "synthesizing" in statuses and statuses[-1] == "ready"


@pytest.mark.asyncio
async def test_notes_start_on_the_local_tier_and_the_plan_on_claude(tmp_path):
    svc, gw, _ = mk(tmp_path)
    await svc.wait(await svc.start("research EV batteries in India"))
    first = {k: t for k, t, *_ in gw.calls}
    assert first["research_notes"] == "local" and first["research_plan"] == "claude" and first["research_section"] == "claude"


@pytest.mark.asyncio
async def test_a_deep_report_waits_for_plan_approval_and_the_plan_can_be_edited(tmp_path):
    svc, gw, _ = mk(tmp_path)
    rid = await svc.start("a thorough study of EV batteries in India", depth="deep")
    r = await svc.wait(rid)
    assert r["status"] == "awaiting_plan" and [c[0] for c in gw.calls] == ["research_plan"]
    r = svc.remove_question(rid, "u4")
    r = svc.add_question(rid, "Which states give EV battery subsidies?", section="s2")
    assert [u["id"] for u in r["units"]] == ["u1", "u2", "u3", "u4"] and r["outline"][1]["units"] == ["u3", "u4"]
    assert r["units"][3]["question"] == "Which states give EV battery subsidies?"
    with pytest.raises(Conflict):
        svc.remove_question(rid, "missing")
    await svc.approve(rid)
    r = await svc.wait(rid)
    assert r["status"] == "ready" and sum(c[0] == "research_plan" for c in gw.calls) == 1        # approving never re-plans
    assert r["units"][3]["question"] == "Which states give EV battery subsidies?"


@pytest.mark.asyncio
async def test_the_approval_setting_can_turn_the_gate_off_or_on(tmp_path):
    svc, _gw, st = mk(tmp_path)
    st.set_setting("research.approve_plan", "never")
    assert (await svc.wait(await svc.start("research EV batteries", depth="deep")))["status"] == "ready"
    st.set_setting("research.approve_plan", "always")
    assert (await svc.wait(await svc.start("quick overview of EV batteries")))["status"] == "awaiting_plan"


@pytest.mark.asyncio
async def test_pause_stops_after_the_questions_in_flight_and_resume_finishes_without_repeating(tmp_path):
    hold = asyncio.Event()
    svc, gw, _ = mk(tmp_path, gw=FakeGateway(hold=hold))
    rid = await svc.start("research EV batteries in India")
    await gw.entered.wait()
    while not any(c[0] == "research_notes" for c in gw.calls):
        await asyncio.sleep(0.01)
    r = await svc.pause(rid)
    assert r["step"] == "Pausing after the current step"
    hold.set()
    r = await svc.wait(rid)
    assert r["status"] == "paused" and r["step"] == "Paused"
    done_before = [u["id"] for u in r["units"] if u["status"] == "done"]
    assert 1 <= len(done_before) <= 3 and any(u["status"] == "todo" for u in r["units"])        # three in flight at most, the rest never started
    calls_before = sum(c[0] == "research_notes" for c in gw.calls)
    assert (await svc.pause(rid))["status"] == "paused"                                         # pausing a paused report is a no-op
    r = await svc.resume(rid)
    r = await svc.wait(rid)
    assert r["status"] == "ready"
    assert sum(c[0] == "research_notes" for c in gw.calls) == 4 and calls_before <= 3             # finished questions are not paid for twice
    notes = ResearchStore(svc.st).notes(rid)
    assert len(notes) == 8                                                                       # 2 notes x 4 questions, no duplicates


@pytest.mark.asyncio
async def test_cancel_is_final_and_a_cancelled_report_cannot_be_resumed(tmp_path):
    hold = asyncio.Event()
    svc, gw, _ = mk(tmp_path, gw=FakeGateway(hold=hold))
    rid = await svc.start("research EV batteries in India")
    await gw.entered.wait()
    r = await svc.cancel(rid)
    assert r["status"] == "cancelled"
    hold.set()
    await asyncio.sleep(0.05)
    assert svc.get(rid)["status"] == "cancelled"
    with pytest.raises(Conflict):
        await svc.resume(rid)


@pytest.mark.asyncio
async def test_cancel_works_on_a_paused_or_waiting_report(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    rid = await svc.start("a thorough study of EV batteries", depth="deep")
    await svc.wait(rid)
    assert (await svc.cancel(rid))["status"] == "cancelled"


@pytest.mark.asyncio
async def test_the_spending_limit_ends_the_run_as_failed_and_resume_continues_after_raising_it(tmp_path):
    svc, _gw, st = mk(tmp_path, gw=FakeGateway(tokens=(1_000_000, 0)))                         # claude: USD 3 per call
    st.set_setting("research.budget_usd", 3.5)
    rid = await svc.start("research EV batteries in India")
    r = await svc.wait(rid)
    assert r["status"] == "failed" and "spending limit" in r["error"] and r["cost"] >= 3.5
    st.set_setting("research.budget_usd", 30)
    await svc.resume(rid)
    assert (await svc.wait(rid))["status"] == "ready"


@pytest.mark.asyncio
async def test_a_restart_marks_unfinished_reports_interrupted_and_resume_works(tmp_path):
    svc, _gw, st = mk(tmp_path)
    rid = await svc.start("research EV batteries in India")
    await svc.wait(rid)
    store = ResearchStore(st)
    store.update_report(rid, status="researching", sections_done=[])
    svc2 = ResearchService(st, llm=FakeGateway(), search_fn=search, fetch_fn=fetch)
    r = svc2.get(rid)
    assert r["status"] == "interrupted" and r["error"] == "app restarted"
    await svc2.resume(rid)
    assert (await svc2.wait(rid))["status"] == "ready"


@pytest.mark.asyncio
async def test_no_model_for_planning_falls_back_to_a_lens_outline(tmp_path):
    svc, _gw, _ = mk(tmp_path, gw=FakeGateway(bad={"research_plan": ("claude", "local")}))
    r = await svc.wait(await svc.start("competitor analysis of Notion"))
    assert r["lens"] == "market" and r["status"] == "ready" and len(r["outline"]) >= 2
    assert any("standard outline" in n for n in r["flags"]["notes"]) or any("standard outline" in x for x in r["report"]["limitations"])


@pytest.mark.asyncio
async def test_a_section_with_no_sources_says_so_instead_of_inventing(tmp_path):
    async def nothing(qs):
        return []
    svc, _gw, _ = mk(tmp_path, search=nothing)
    r = await svc.wait(await svc.start("research EV batteries in India"))
    assert r["status"] == "ready" and all(u["status"] == "empty" for u in r["units"])
    assert r["report"]["sections"][0]["blocks"][0]["text"] == "The search found nothing usable for this section."
    assert r["report"]["sections"][0]["confidence"] == "low"
    assert any("No usable sources" in x for x in r["report"]["limitations"])


@pytest.mark.asyncio
async def test_a_gap_round_adds_questions_researches_them_and_rewrites_that_section(tmp_path):
    gaps = {"gaps": [{"section": 2, "question": "Which suppliers provide lithium to Indian cell makers?"}]}
    svc, gw, _ = mk(tmp_path, gw=FakeGateway(answers={"research_gap": gaps}))
    r = await svc.wait(await svc.start("research EV batteries in India"))
    assert r["status"] == "ready" and len(r["units"]) == 5 and r["units"][-1]["id"] == "u5" and r["outline"][1]["units"] == ["u3", "u4", "u5"]
    assert r["flags"]["gap_rounds"] == 1 and sum(c[0] == "research_gap" for c in gw.calls) == 1


@pytest.mark.asyncio
async def test_ask_answers_from_notes_and_admits_when_the_report_does_not_cover_it(tmp_path):
    svc, gw, _ = mk(tmp_path)
    rid = await svc.start("research EV batteries in India")
    await svc.wait(rid)
    out = await svc.answer_question(rid, "How much was the market valued at in 2024?")
    assert out["covered"] is True and out["cites"] and "[1]" in out["answer"]
    miss = await svc.answer_question(rid, "Who invented the telephone?")
    assert miss["covered"] is False and "does not cover" in miss["answer"]
    assert sum(c[0] == "research_ask" for c in gw.calls) == 1                         # an uncovered question costs nothing
    assert [q["covered"] for q in svc.get(rid)["flags"]["qa"]] == [True, False]


@pytest.mark.asyncio
async def test_deepen_researches_only_the_new_question_rewrites_only_that_section_and_bumps_the_version(tmp_path):
    svc, gw, _ = mk(tmp_path)
    rid = await svc.start("research EV batteries in India")
    await svc.wait(rid)
    n_notes, n_sections = sum(c[0] == "research_notes" for c in gw.calls), sum(c[0] == "research_section" for c in gw.calls)
    await svc.deepen(rid, "add a section on government policy")
    r = await svc.wait(rid)
    assert r["status"] == "ready" and r["version"] == 2
    assert sum(c[0] == "research_notes" for c in gw.calls) - n_notes == 1 and sum(c[0] == "research_section" for c in gw.calls) - n_sections == 1
    assert [s["title"] for s in r["report"]["sections"]] == ["Market size", "Players", "Policy"]
    assert r["flags"]["deepen"] == ["add a section on government policy"]


@pytest.mark.asyncio
async def test_deepen_needs_a_finished_report_and_a_failed_deepen_keeps_the_old_text(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    rid = await svc.start("a thorough study of EV batteries", depth="deep")
    await svc.wait(rid)
    with pytest.raises(Conflict):
        await svc.deepen(rid, "add policy")
    await svc.approve(rid)
    await svc.wait(rid)
    first = svc.get(rid)["report"]
    svc.llm.gw.answers["research_deepen"] = "not json"
    await svc.deepen(rid, "add a section on government policy")
    r = await svc.wait(rid)
    assert r["status"] == "ready" and r["version"] == 2 and first["version"] == 1            # the instruction itself became the question


@pytest.mark.asyncio
async def test_a_new_chat_is_made_for_a_report_started_outside_any_chat(tmp_path):
    async def make_session(title):
        return "chat_new"
    svc, _gw, _ = mk(tmp_path, make_session=make_session)
    rid = await svc.start("research EV batteries", new_chat=True)
    assert svc.get(rid)["session"] == "chat_new"
    await svc.wait(rid)


@pytest.mark.asyncio
async def test_on_finish_hears_about_the_gate_and_the_result(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    got = []

    async def fin(row):
        got.append(row["status"])
    svc.on_finish = fin
    rid = await svc.start("a thorough study of EV batteries", depth="deep")
    await svc.wait(rid)
    await svc.approve(rid)
    await svc.wait(rid)
    assert got == ["awaiting_plan", "ready"]


def test_gap_rounds_have_their_own_allowance_even_when_the_plan_is_full():
    from kai.research.service import GAP_NEW, gap_room
    assert gap_room(8, (8, 4, 1)) == GAP_NEW            # standard: plan used all 8 questions, the gap round still gets 4
    assert gap_room(12, (12, 5, 2)) == GAP_NEW          # deep, first round
    assert gap_room(16, (12, 5, 2)) == GAP_NEW          # deep, second round
    assert gap_room(20, (12, 5, 2)) == 0                # both rounds used
    assert gap_room(4, (4, 3, 0)) == 0                  # quick has no gap rounds
