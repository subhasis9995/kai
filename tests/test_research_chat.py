"""PR-09 / R-5, R-6: the whole chat path - a plain request starts the job in this chat, control words and follow-ups reach it, the result is posted back."""
import asyncio

from tests.test_chat_agent_routing import DummyHands
from tests.test_research_service import FakeGateway, fetch, search

from kai.chat import ChatEngine
from kai.research.service import ResearchService
from kai.research.tools import on_research_finished, on_research_started, register_research_tools
from kai.store import Store
from kai.tools_registry import ToolRegistry


def make(tmp_path, gw=None):
    st = Store(tmp_path / "c.db")
    sid = "sess_r"
    st.create_session(sid)
    svc = ResearchService(st, llm=gw or FakeGateway(), search_fn=search, fetch_fn=fetch)
    reg = ToolRegistry()
    register_research_tools(reg, svc)

    calls = []

    async def llm(kind, prompt):
        if kind != "title":   # PCH-06: the background chat title is not part of routing
            calls.append(kind)
        return "Hello!"

    engine = ChatEngine(st, llm, search=None, session=sid)
    engine.model_calls = calls
    engine.hands = DummyHands(reg)
    engine.research = svc
    svc.on_finish = lambda row: on_research_finished(engine, row)
    svc.on_start = lambda row: on_research_started(engine, row)
    return engine, svc, st, sid



async def test_a_plain_request_starts_a_tracked_job_in_this_chat_and_the_summary_comes_back(tmp_path):
    engine, svc, st, sid = make(tmp_path)
    res = await engine.handle("do a deep research on EV batteries in India", sid)
    meta = res[0]["meta"]
    assert "Started" in res[0]["content"] and meta["work"]["source"] == "research" and meta["research_report"]
    rid = meta["research_report"]
    assert svc.get(rid)["session"] == sid and svc.get(rid)["depth"] == "deep"
    r = await svc.wait(rid)
    assert r["status"] == "awaiting_plan"                                                   # deep: the plan is shown first
    plan_msg = [m for m in await st.a.get_chat(sid) if "research plan" in m["content"]]
    assert plan_msg and plan_msg[0]["meta"]["work"]["id"] == rid
    res = await engine.handle("go", sid)
    assert res[0]["content"].startswith("Plan approved.")
    r = await svc.wait(rid)
    assert r["status"] == "ready"
    done = [m for m in await st.a.get_chat(sid) if m["content"].startswith("# EV batteries in India: report")]
    assert done and done[0]["meta"]["status"] == "ready"


async def test_pause_status_resume_and_stop_words_are_handled_in_the_chat(tmp_path):
    hold = asyncio.Event()
    engine, svc, st, sid = make(tmp_path, FakeGateway(hold=hold))
    rid = (await engine.handle("research EV batteries in India", sid))[0]["meta"]["research_report"]
    while not any(c[0] == "research_notes" for c in svc.llm.gw.calls):
        await asyncio.sleep(0.01)
    assert "questions answered" in (await engine.handle("status", sid))[0]["content"]
    assert "Pausing" in (await engine.handle("pause", sid))[0]["content"]
    hold.set()
    await svc.wait(rid)
    assert svc.get(rid)["status"] == "paused"
    assert "Continuing" in (await engine.handle("resume", sid))[0]["content"]
    await svc.wait(rid)
    assert svc.get(rid)["status"] == "ready"
    assert "Stopped" not in (await engine.handle("status", sid))[0]["content"]


async def test_stop_cancels_a_running_report(tmp_path):
    hold = asyncio.Event()
    engine, svc, st, sid = make(tmp_path, FakeGateway(hold=hold))
    rid = (await engine.handle("research EV batteries in India", sid))[0]["meta"]["research_report"]
    while not any(c[0] == "research_notes" for c in svc.llm.gw.calls):
        await asyncio.sleep(0.01)
    assert "Stopped" in (await engine.handle("stop", sid))[0]["content"]
    assert svc.get(rid)["status"] == "cancelled"
    hold.set()


async def test_a_later_question_is_answered_from_the_report_and_a_deepen_request_grows_it(tmp_path):
    engine, svc, st, sid = make(tmp_path)
    rid = (await engine.handle("research EV batteries in India", sid))[0]["meta"]["research_report"]
    await svc.wait(rid)
    res = await engine.handle("How much was the EV battery market valued at in 2024?", sid)
    assert "[1]" in res[0]["content"] and res[0]["meta"]["research_report"] == rid and res[0]["meta"]["sources"][0]["n"] == 1
    res = await engine.handle("go deeper on government policy", sid)
    assert "Adding that" in res[0]["content"]
    await svc.wait(rid)
    assert svc.get(rid)["version"] == 2


async def test_words_that_are_not_about_the_report_go_the_normal_way(tmp_path):
    engine, svc, st, sid = make(tmp_path)
    rid = (await engine.handle("research EV batteries in India", sid))[0]["meta"]["research_report"]
    await svc.wait(rid)
    assert engine.model_calls == []                                              # nothing so far needed the chat model
    res = await engine.handle("what time is it in Tokyo?", sid)
    assert engine.model_calls and "research_report" not in (res[0].get("meta") or {})       # reached the chat model: the research chat does not swallow it
