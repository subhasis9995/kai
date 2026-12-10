"""PBD-06: the whole chat path with a real ChatEngine - /build, a plain app request, /task routing, gate words, result cards."""
from __future__ import annotations

from tests.test_build_api import env  # noqa: F401
from tests.test_chat_agent_routing import DummyHands

from kai.build.chat import on_build_finished, on_build_started
from kai.chat import ChatEngine
from kai.tools_registry import ToolRegistry


def make(env_):
    svc, c, fake, tree, root = env_
    st = svc.st
    sid = "sess_b"
    st.create_session(sid)
    calls = []

    async def llm(kind, prompt):
        if kind != "title":
            calls.append(kind)
        return "Hello!"

    engine = ChatEngine(st, llm, search=None, session=sid)
    engine.model_calls = calls
    engine.hands = DummyHands(ToolRegistry())
    engine.build = svc
    svc.on_finish = lambda row: on_build_finished(engine, row)
    svc.on_start = lambda row: on_build_started(engine, row)
    return engine, svc, st, sid, fake, tree


async def test_slash_build_starts_a_job_then_go_and_changes_words_drive_it(env):  # noqa: F811
    engine, svc, st, sid, fake, tree = make(env)
    res = await engine.handle("/build a tiny todo command line tool", sid)
    meta = res[0]["meta"]
    assert "Started building" in res[0]["content"] and meta["work"]["source"] == "build"
    jid = meta["build_job"]
    assert engine.model_calls == []                                                   # a slash hint needs no model call to route
    assert (await svc.wait(jid))["status"] == "awaiting_approval"
    gate_msgs = [m for m in await st.a.get_chat(sid) if "ready for your review" in m["content"]]
    assert gate_msgs and "the PRD" in gate_msgs[0]["content"]
    res = await engine.handle("changes: add a CSV export command", sid)
    assert "revising the prd" in res[0]["content"]
    await svc.wait(jid)
    assert "add a CSV export command" in fake.calls[-1]["prompt"]
    res = await engine.handle("go", sid)
    assert res[0]["content"].startswith("Approved the prd")
    await svc.wait(jid)
    res = await engine.handle("status", sid)
    assert "awaiting approval" in res[0]["content"]
    res = await engine.handle("stop", sid)
    assert res[0]["content"].startswith("Stopped the build") and svc.get(jid)["status"] == "cancelled"


async def test_task_with_an_app_idea_starts_a_build_but_other_tasks_keep_the_old_path(env):  # noqa: F811
    engine, svc, st, sid, fake, tree = make(env)
    res = await engine.handle("/task make me a todo web app with login", sid)
    assert res[0]["meta"]["agent"] == "build"
    await svc.wait(res[0]["meta"]["build_job"])
    before = len(svc.list())
    res = await engine.handle("/task rename the files in my downloads", sid)
    assert len(svc.list()) == before and res[0]["meta"].get("agent") != "build"


async def test_the_setting_can_turn_task_routing_off(env):  # noqa: F811
    engine, svc, st, sid, fake, tree = make(env)
    st.set_setting("build.on_task", False)
    res = await engine.handle("/task make me a todo web app with login", sid)
    assert (res[0].get("meta") or {}).get("agent") != "build" and svc.list() == []


async def test_without_the_service_build_is_plain_text(env):  # noqa: F811
    engine, svc, st, sid, fake, tree = make(env)
    engine.build = None
    res = await engine.handle("/build a tiny todo command line tool", sid)
    assert (res[0].get("meta") or {}).get("agent") != "build" and svc.list() == []
