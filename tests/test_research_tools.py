"""PR-09, PR-10 / R-5, R-6: command, chat intents, chat cards, tool registration, HTTP API, work-board rows."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from tests.test_research_service import FakeGateway, fetch, mk, search

from kai.errors import install_handlers
from kai.research import tools as T
from kai.research.api import make_research_api
from kai.research.service import ResearchService
from kai.store import Store
from kai.tools_registry import ToolRegistry
from kai.work import WorkBoard, research_progress, research_rows


@pytest.mark.parametrize("text,intent", [
    ("pause", "pause"), ("Please pause it.", "pause"), ("hold on", "pause"), ("stop", "stop"), ("cancel the research", "stop"),
    ("resume", "resume"), ("continue", "resume"), ("keep going", "resume"), ("try again", "resume"),
    ("go", "approve"), ("go ahead", "approve"), ("ok go ahead", "approve"), ("looks good", "approve"),
    ("status", "status"), ("how far", "status"), ("what's the progress?", "status"),
    ("stop the music and tell me a long story about kittens", None), ("pause the build server for me tonight", None), ("", None),
])
def test_control_words(text, intent):
    assert T.control_intent(text) == intent


@pytest.mark.asyncio
async def test_start_command_returns_a_work_card_meta_and_usage_without_a_topic(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    reply, meta = await T.run_research_command(svc, "", session="s1")
    assert "Usage: /research" in reply and meta == {}
    reply, meta = await T.run_research_command(svc, "do a deep research on EV batteries in India", session="s1")
    assert "pause" in reply and meta["work"]["source"] == "research" and meta["research_report"] == meta["work"]["id"]
    assert svc.get(meta["research_report"])["depth"] == "deep" and "show you the plan first" in reply
    await svc.cancel(meta["research_report"])


@pytest.mark.asyncio
async def test_control_targets_only_exist_when_they_make_sense_for_this_chat(tmp_path):
    hold = asyncio.Event()
    svc, gw, _ = mk(tmp_path, gw=FakeGateway(hold=hold))
    assert T.control_target(svc, "s1", "pause") is None                                   # no report in this chat
    rid = await svc.start("research EV batteries in India", session="s1")
    await gw.entered.wait()
    assert T.control_target(svc, "s1", "pause")[1] == "pause" and T.control_target(svc, "s1", "resume") is None
    assert T.control_target(svc, "other", "pause") is None
    reply, meta = await T.control_reply(svc, svc.get(rid), "status")
    assert "questions answered" in reply and meta["work"]["id"] == rid
    reply, _ = await T.control_reply(svc, svc.get(rid), "pause")
    assert "Pausing" in reply
    hold.set()
    await svc.wait(rid)
    assert svc.get(rid)["status"] == "paused" and T.control_target(svc, "s1", "resume")[1] == "resume"
    reply, meta = await T.control_reply(svc, svc.get(rid), "resume")
    assert "Continuing" in reply
    await svc.wait(rid)
    assert svc.get(rid)["status"] == "ready"


@pytest.mark.asyncio
async def test_go_approves_a_waiting_plan_and_stop_cancels_it(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    rid = await svc.start("a thorough study of EV batteries", session="s1", depth="deep")
    await svc.wait(rid)
    r, intent = T.control_target(svc, "s1", "go")
    assert intent == "approve"
    reply, _ = await T.control_reply(svc, r, "approve")
    assert reply.startswith("Plan approved.")
    await svc.wait(rid)
    assert svc.get(rid)["status"] == "ready"
    rid2 = await svc.start("a thorough study of solar", session="s2", depth="deep")
    await svc.wait(rid2)
    reply, _ = await T.control_reply(svc, svc.get(rid2), "stop")
    assert "Stopped" in reply and svc.get(rid2)["status"] == "cancelled"


@pytest.mark.asyncio
async def test_follow_ups_are_recognised_only_for_a_fresh_finished_report_of_this_chat(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    rid = await svc.start("research EV batteries in India", session="s1")
    assert T.follow_up_target(svc, "s1", "How big was the EV battery market?") is None            # not finished yet
    await svc.wait(rid)
    assert T.follow_up_target(svc, "s1", "go deeper on government policy")[1] == "deepen"
    assert T.follow_up_target(svc, "s1", "How big was the EV battery market in 2024?")[1] == "ask"
    assert T.follow_up_target(svc, "s1", "Who won the cricket match yesterday?") is None           # nothing in common with the report
    assert T.follow_up_target(svc, "s1", "thanks") is None
    assert T.follow_up_target(svc, "s2", "go deeper on government policy") is None
    reply, meta = await T.follow_up_reply(svc, svc.get(rid), "ask", "How big was the EV battery market in 2024?")
    assert "[1]" in reply and meta["sources"][0]["n"] == 1 and meta["research_report"] == rid
    reply, meta = await T.follow_up_reply(svc, svc.get(rid), "deepen", "add a section on government policy")
    assert "Adding that" in reply
    await svc.wait(rid)
    assert svc.get(rid)["version"] == 2


class FakeChat:
    def __init__(self):
        self.sent, self.unread = [], []
        self.st = SimpleNamespace(a=SimpleNamespace(set_session_unread=self._unread))
        self.event_bus = SimpleNamespace(publish=lambda ev, p: self.sent.append(("event", ev)))

    async def _unread(self, sid, v):
        self.unread.append(sid)

    async def _final(self, sid, kind, body, meta=None):
        self.sent.append((sid, body, meta))


@pytest.mark.asyncio
async def test_the_chat_gets_the_plan_then_the_summary_with_the_work_card_meta(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    chat = FakeChat()
    svc.on_finish = lambda row: T.on_research_finished(chat, row)
    rid = await svc.start("a thorough study of EV batteries in India", session="s1", depth="deep")
    await svc.wait(rid)
    sid, body, meta = chat.sent[0]
    assert sid == "s1" and "research plan" in body and "Market size" in body and "- EV battery market size India 2025" in body and meta["work"]["id"] == rid
    await svc.approve(rid)
    await svc.wait(rid)
    sid, body, meta = [x for x in chat.sent if x[0] == "s1"][1]
    assert body.startswith("# EV batteries in India: report") and "sections from" in body and meta["research_report"] == rid and meta["status"] == "ready"
    assert chat.unread == ["s1", "s1"]


@pytest.mark.asyncio
async def test_a_failed_report_tells_the_chat_how_to_resume(tmp_path):
    svc, _gw, st = mk(tmp_path, gw=FakeGateway(tokens=(1_000_000, 0)))
    st.set_setting("research.budget_usd", 3.5)
    chat = FakeChat()
    svc.on_finish = lambda row: T.on_research_finished(chat, row)
    await svc.wait(await svc.start("research EV batteries in India", session="s1"))
    assert "stopped" in chat.sent[0][1] and "resume" in chat.sent[0][1]


@pytest.mark.asyncio
async def test_the_tool_starts_a_report_in_the_calling_chat_and_posts_the_card(tmp_path):
    from kai.turnctx import current_session
    svc, _gw, _ = mk(tmp_path)
    chat, reg = FakeChat(), ToolRegistry()
    svc.on_start = lambda row: T.on_research_started(chat, row)
    assert T.register_research_tools(reg, svc) == ["deep_research"]
    tool = reg.get("deep_research")
    assert tool is not None and tool.risk == tool.risk.WRITE_LOCAL
    current_session.set("s9")
    out = await tool.handler("EV batteries in India", depth="quick")
    assert "job id" in out and svc.list(5)[0]["session"] == "s9" and svc.list(5)[0]["depth"] == "quick"
    assert chat.sent[0][0] == "s9" and chat.sent[0][2]["work"]["source"] == "research"
    await svc.wait(svc.list(5)[0]["id"])


# ---- work board rows ---------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_work_rows_show_sections_as_the_plan_and_the_right_buttons(tmp_path):
    hold = asyncio.Event()
    svc, gw, _ = mk(tmp_path, gw=FakeGateway(hold=hold))
    rid = await svc.start("research EV batteries in India", session="s1")
    await gw.entered.wait()
    while not any(u["status"] == "running" for u in svc.get(rid)["units"]):
        await asyncio.sleep(0.01)
    row = next(r for r in research_rows(svc) if r["id"] == rid)
    assert row["source"] == "research" and row["status"] == "running" and row["plan"] == ["Market size", "Players"] and row["plan_status"]["Market size"] == "running"
    assert row["cancel"] is True and row["pause"] is True and row["resume"] is False and row["link"] == f"/research/{rid}" and row["session"] == "s1"
    assert 0.05 <= row["progress"] < 0.65 and row["step"].startswith("Researching")
    hold.set()
    await svc.wait(rid)
    row = next(r for r in research_rows(svc) if r["id"] == rid)
    assert row["status"] == "done" and row["progress"] == 1.0 and row["pause"] is False and row["cost"] > 0


@pytest.mark.asyncio
async def test_the_board_routes_pause_resume_cancel_and_labels_the_plan_gate(tmp_path):
    svc, _gw, _ = mk(tmp_path)
    board = WorkBoard()

    async def resume(rid):
        return await (svc.approve(rid) if svc.get(rid)["status"] == "awaiting_plan" else svc.resume(rid))
    board.register("research", lambda: research_rows(svc), svc.cancel, resume, svc.pause)
    rid = await svc.start("a thorough study of EV batteries", depth="deep")
    await svc.wait(rid)
    row = board.get("research", rid)
    assert row["status"] == "waiting" and row["resume"] is True and row["resume_label"] == "Approve plan" and row["pause"] is False
    await board.resume("research", rid)
    await svc.wait(rid)
    assert svc.get(rid)["status"] == "ready"
    rid2 = await svc.start("a thorough study of solar", depth="deep")
    await svc.wait(rid2)
    await board.cancel("research", rid2)
    assert board.get("research", rid2)["status"] == "cancelled"


def test_progress_moves_forward_through_the_pipeline():
    base = {"units": [{"status": "done"}, {"status": "todo"}], "outline": [{"id": "s1"}, {"id": "s2"}], "sections_done": []}
    assert research_progress({**base, "status": "planning", "units": []}) == pytest.approx(0.03)
    assert research_progress({**base, "status": "researching"}) == pytest.approx(0.35)
    assert research_progress({**base, "status": "synthesizing", "sections_done": ["s1"]}) == pytest.approx(0.8)
    assert research_progress({**base, "status": "reviewing"}) == pytest.approx(0.96)
    assert research_progress({**base, "status": "ready"}) == 1.0


# ---- HTTP API ------------------------------------------------------------------------------------------------------------------
@pytest.fixture
async def api(tmp_path):
    st = Store(tmp_path / "a.db")
    svc = ResearchService(st, llm=FakeGateway(), search_fn=search, fetch_fn=fetch)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_research_api(svc))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, svc


async def test_api_start_read_markdown_and_list(api):
    c, svc = api
    r = await c.post("/api/research", json={"topic": "research EV batteries in India", "depth": "quick"})
    assert r.status_code == 200
    rid = r.json()["id"]
    await svc.wait(rid)
    got = (await c.get(f"/api/research/{rid}")).json()
    assert got["status"] == "ready" and got["report"]["sections"] and got["sources"] and "draft" not in got["flags"]
    md = await c.get(f"/api/research/{rid}/markdown")
    assert md.status_code == 200 and md.text.startswith("# EV batteries in India") and "attachment" in md.headers["content-disposition"]
    listing = (await c.get("/api/research")).json()["reports"]
    assert [x["id"] for x in listing] == [rid] and "report" not in listing[0] and "markdown" not in listing[0]
    assert (await c.post("/api/research", json={"topic": "x"})).status_code in (400, 422)


async def test_api_plan_gate_edit_approve_and_conflicts(api):
    c, svc = api
    rid = (await c.post("/api/research", json={"topic": "a thorough study of EV batteries", "depth": "deep"})).json()["id"]
    await svc.wait(rid)
    got = (await c.get(f"/api/research/{rid}")).json()
    assert got["status"] == "awaiting_plan" and len(got["units"]) == 4
    assert (await c.get(f"/api/research/{rid}/markdown")).status_code == 409
    got = (await c.delete(f"/api/research/{rid}/questions/u4")).json()
    assert [u["id"] for u in got["units"]] == ["u1", "u2", "u3"]
    got = (await c.post(f"/api/research/{rid}/questions", json={"question": "Which states give EV battery subsidies?", "section": "s2"})).json()
    assert got["units"][-1]["question"].startswith("Which states")
    assert (await c.post(f"/api/research/{rid}/pause")).json()["status"] == "awaiting_plan"       # waiting already
    assert (await c.post(f"/api/research/{rid}/approve")).status_code == 200
    await svc.wait(rid)
    assert (await c.post(f"/api/research/{rid}/approve")).status_code == 409
    assert (await c.delete(f"/api/research/{rid}/questions/u1")).status_code == 409                # a finished report's plan is not editable


async def test_api_ask_and_deepen(api):
    c, svc = api
    rid = (await c.post("/api/research", json={"topic": "research EV batteries in India"})).json()["id"]
    await svc.wait(rid)
    a = (await c.post(f"/api/research/{rid}/ask", json={"text": "How big was the market valued in 2024?"})).json()
    assert a["covered"] is True and a["cites"]
    d = await c.post(f"/api/research/{rid}/deepen", json={"text": "add a section on government policy"})
    assert d.status_code == 200
    await svc.wait(rid)
    assert (await c.get(f"/api/research/{rid}")).json()["version"] == 2
    assert (await c.post("/api/research/rsch_nope/cancel")).status_code == 404


async def test_api_settings_read_validate_and_apply(api):
    c, svc = api
    assert (await c.get("/api/research/settings")).json() == {"budget_usd": 3.0, "approve_plan": "deep", "budget_max_usd": 30.0}
    got = (await c.put("/api/research/settings", json={"budget_usd": 5, "approve_plan": "never"})).json()
    assert got["budget_usd"] == 5.0 and got["approve_plan"] == "never"
    assert (await c.put("/api/research/settings", json={"approve_plan": "sometimes"})).status_code in (400, 422)
    assert (await c.put("/api/research/settings", json={"budget_usd": 99})).status_code in (400, 422)
    rid = (await c.post("/api/research", json={"topic": "a thorough study of EV batteries", "depth": "deep"})).json()["id"]
    await svc.wait(rid)
    assert (await c.get(f"/api/research/{rid}")).json()["status"] == "ready"                  # approval turned off: a deep run starts at once
