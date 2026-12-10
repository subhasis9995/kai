import inspect
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from kai.chat import ChatEngine
from kai.chat_cards import CardCommands
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class DummyExecutor:
    def __init__(self, reg):
        self.reg = reg
        self.calls = []

    async def execute(self, tool, args, ctx=None, tracker=None):
        self.calls.append((tool, args))
        t = self.reg.get(tool)
        val = t.handler(**args)
        if inspect.isawaitable(val):
            val = await val
        return SimpleNamespace(status="ok", value=val, reason="", review_id=None, error_code=None)


class DummyHands:
    def __init__(self, reg):
        self.registry = reg
        self.executor = DummyExecutor(reg)


def make_engine(st, sid, reg, llm):
    hands = DummyHands(reg)
    engine = ChatEngine(st, llm, search=None, session=sid)
    engine.card_commands = CardCommands(hands)
    return engine, hands


@pytest.mark.asyncio
async def test_agent_chat_calls_cal_list_for_calendar_free_text(tmp_path):
    st = Store(tmp_path / "test.db")
    sid = "sess_cal"
    st.create_session(sid)

    reg = ToolRegistry()

    class CalArgs(BaseModel):
        start: str = ""
        end: str = ""

    def cal_list(start="", end=""):
        return [{"summary": "Standup"}, {"summary": "1:1"}]

    reg.register(Tool("cal_list", "", CalArgs, Risk.READ, cal_list, untrusted_output=True))

    calls = {"n": 0}

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if kind == "chat_step":
            calls["n"] += 1
            if calls["n"] == 1:
                return json.dumps({"tool": "cal_list", "args": {"start": "2026-09-28", "end": "2026-10-05"}})
            return json.dumps({"final": "You have 2 events today."})
        return "Hello!"

    engine, hands = make_engine(st, sid, reg, llm)
    res = await engine.handle("what's on my calendar", sid)
    assert len(res) == 1
    assert "2 events" in res[0]["content"]
    assert hands.executor.calls and hands.executor.calls[0][0] == "cal_list"


@pytest.mark.asyncio
async def test_agent_chat_answers_directly_without_tool_call(tmp_path):
    st = Store(tmp_path / "test.db")
    sid = "sess_direct"
    st.create_session(sid)

    reg = ToolRegistry()

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if kind == "chat_step":
            return json.dumps({"final": "Paris is the capital of France."})
        return "Hello!"

    engine, hands = make_engine(st, sid, reg, llm)
    res = await engine.handle("what is the capital of france", sid)
    assert len(res) == 1
    assert "Paris" in res[0]["content"]
    assert hands.executor.calls == []


@pytest.mark.asyncio
async def test_agent_chat_falls_back_to_plain_chat_when_hands_unavailable(tmp_path):
    st = Store(tmp_path / "test.db")
    sid = "sess_nohands"
    st.create_session(sid)

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        return "Plain reply."

    engine = ChatEngine(st, llm, search=None, session=sid)
    res = await engine.handle("random musing", sid)
    assert len(res) == 1
    assert res[0]["content"] == "Plain reply."


@pytest.mark.asyncio
async def test_agent_chat_uses_web_search_tool_for_current_facts(tmp_path, monkeypatch):
    st = Store(tmp_path / "test.db")
    sid = "sess_web"
    st.create_session(sid)

    reg = ToolRegistry()
    from kai.search import register_search_tool
    register_search_tool(reg)

    async def fake_web_search(query, n=5, ddgs=None):
        return [{"title": "Today's weather", "url": "https://x", "snippet": "sunny"}]

    monkeypatch.setattr("kai.search.web_search", fake_web_search)

    calls = {"n": 0}

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "search"})
        if kind == "chat_step":
            calls["n"] += 1
            if calls["n"] == 1:
                assert "web_search" in prompt
                return json.dumps({"tool": "web_search", "args": {"query": "weather today"}})
            return json.dumps({"final": "It's sunny today."})
        return "Hello!"

    engine, hands = make_engine(st, sid, reg, llm)
    res = await engine.handle("what's the weather today", sid)
    assert len(res) == 1
    assert "sunny" in res[0]["content"]
    assert hands.executor.calls and hands.executor.calls[0][0] == "web_search"


# ---------------------------------------------------------------- PC-16 (C-B8): chat can act
@pytest.mark.asyncio
async def test_agent_chat_write_tool_review_renders_inline_card_not_redirect(tmp_path):
    """The old `_agent_chat` capped the loop at `max_risk=Risk.READ`, so a WRITE_EXTERNAL tool could never
    even be advertised to the model, let alone reach a `review` outcome - proving the ceiling is gone requires
    registering a write-risk tool and having the fake model actually call it. On review, PC-16 wants the chat
    stream itself to carry `review_id`/`run_id` for an inline approve/reject card, not the old dead-end
    "check Activity" redirect string."""
    st = Store(tmp_path / "test.db")
    sid = "sess_review"
    st.create_session(sid)

    reg = ToolRegistry()

    class MailArgs(BaseModel):
        to: str

    reg.register(Tool("mail_send", "send an email", MailArgs, Risk.WRITE_EXTERNAL, lambda to: "sent"))

    hands = DummyHands(reg)

    class ReviewExecutor(DummyExecutor):
        async def execute(self, tool, args, ctx=None, tracker=None):
            self.calls.append((tool, args))
            if tool == "mail_send":
                return SimpleNamespace(status="review", value=None, reason="this changes money",
                                       review_id="r1", error_code=None)
            return await super().execute(tool, args, ctx, tracker)

    hands.executor = ReviewExecutor(reg)

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if kind == "chat_step":
            # A Risk.READ ceiling would have hidden mail_send from the tools list rendered into the prompt.
            assert "mail_send" in prompt
            return json.dumps({"tool": "mail_send", "args": {"to": "boss@example.com"}})
        return "Hello!"

    engine = ChatEngine(st, llm, search=None, session=sid)
    engine.card_commands = CardCommands(hands)

    res = await engine.handle("send an email to my boss", sid)
    assert len(res) == 1
    msg = res[0]
    assert "check Activity" not in msg["content"]
    assert msg["meta"]["run_id"]
    assert msg["meta"]["review_id"] == "r1"

    row = engine.runs.get(msg["meta"]["run_id"])
    assert row["kind"] == "chat" and row["status"] == "awaiting_review" and row["review_id"] == "r1"


@pytest.mark.asyncio
async def test_agent_chat_max_steps_raised_past_old_six_step_cap(tmp_path):
    """The old loop hard-coded `max_steps=6`; `Cognition`'s default is 12 (C-B8). A model that calls a cheap
    READ tool 8 times before finalising would have exhausted the old cap (falling back to plain chat, never
    reaching its real final answer) but must complete cleanly now."""
    st = Store(tmp_path / "test.db")
    sid = "sess_steps"
    st.create_session(sid)

    reg = ToolRegistry()

    class PingArgs(BaseModel):
        n: int = 0

    reg.register(Tool("ping", "", PingArgs, Risk.READ, lambda n=0: "pong"))

    calls = {"n": 0}

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if kind == "chat_step":
            calls["n"] += 1
            # Each call uses a different arg so AgentLoop's stall-detection (identical action 3x running)
            # never fires - this test is only about proving max_steps=12 survives past the old cap of 6.
            if calls["n"] <= 8:
                return json.dumps({"tool": "ping", "args": {"n": calls["n"]}})
            return json.dumps({"final": "done after many pings"})
        return "Hello!"

    engine, hands = make_engine(st, sid, reg, llm)
    res = await engine.handle("ping repeatedly then answer", sid)
    assert len(res) == 1
    assert "done after many pings" in res[0]["content"]
    assert len(hands.executor.calls) == 8
