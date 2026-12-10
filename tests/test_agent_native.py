"""H-L3 / ADR-019 D5: Native tool calling on the local tier."""
from unittest.mock import AsyncMock

import pytest

from kai.agent_loop import Act, Final, LLMActionModel
from kai.agent_native import NativeActionModel, native_supported
from kai.audit import Audit
from kai.cognition import TieredModel
from kai.errors import BadOutput
from kai.gateway_llm import GatewayLLM, ToolReply
from kai.store import Store
from kai.usage import Ledger


class FakeGateway:
    def __init__(self, reply: ToolReply | None = None):
        self.reply = reply
        self.replies: list[ToolReply] = []
        self.calls: list[dict] = []

    async def ask_tools(self, kind, messages, tools, *, ref="", feature="chat"):
        self.calls.append({"kind": kind, "messages": messages, "tools": tools, "ref": ref, "feature": feature})
        if self.replies:
            return self.replies.pop(0)
        return self.reply


SAMPLE_TOOLS = [
    {
        "name": "web_search",
        "description": "Search the web",
        "parameters": {
            "type": "object",
            "properties": {"q": {"type": "string"}},
            "required": ["q"],
        },
    }
]


@pytest.mark.asyncio
async def test_native_action_model_tool_call_returns_act():
    reply = ToolReply(
        text="",
        calls=[{"function": {"name": "web_search", "arguments": {"q": "python"}}}],
        tier="local",
        model="qwen",
        in_tokens=10,
        out_tokens=10,
        ms=50,
    )
    gw = FakeGateway(reply)
    model = NativeActionModel(gw)
    res = await model.next("search python", [], SAMPLE_TOOLS)
    assert isinstance(res, Act)
    assert res.tool == "web_search"
    assert res.args == {"q": "python"}


@pytest.mark.asyncio
async def test_native_action_model_json_string_arguments():
    reply = ToolReply(
        text="",
        calls=[{"function": {"name": "web_search", "arguments": '{"q": "python"}'}}],
        tier="local",
        model="qwen",
        in_tokens=10,
        out_tokens=10,
        ms=50,
    )
    gw = FakeGateway(reply)
    model = NativeActionModel(gw)
    res = await model.next("search python", [], SAMPLE_TOOLS)
    assert isinstance(res, Act)
    assert res.tool == "web_search"
    assert res.args == {"q": "python"}


@pytest.mark.asyncio
async def test_native_action_model_content_only_returns_final():
    reply = ToolReply(
        text="The weather is sunny in Tokyo.",
        calls=[],
        tier="local",
        model="qwen",
        in_tokens=10,
        out_tokens=10,
        ms=50,
    )
    gw = FakeGateway(reply)
    model = NativeActionModel(gw)
    res = await model.next("weather in tokyo", [], SAMPLE_TOOLS)
    assert isinstance(res, Final)
    assert res.text == "The weather is sunny in Tokyo."


@pytest.mark.asyncio
async def test_native_action_model_unknown_tool_retry_then_valid():
    r1 = ToolReply(
        text="",
        calls=[{"function": {"name": "non_existent_tool", "arguments": {}}}],
        tier="local",
        model="qwen",
        in_tokens=10,
        out_tokens=10,
        ms=50,
    )
    r2 = ToolReply(
        text="",
        calls=[{"function": {"name": "web_search", "arguments": {"q": "python"}}}],
        tier="local",
        model="qwen",
        in_tokens=10,
        out_tokens=10,
        ms=50,
    )
    gw = FakeGateway()
    gw.replies = [r1, r2]
    model = NativeActionModel(gw)
    res = await model.next("search", [], SAMPLE_TOOLS)
    assert isinstance(res, Act)
    assert res.tool == "web_search"
    assert len(gw.calls) == 2
    # Second call includes the unknown tool correction message
    last_msg = gw.calls[1]["messages"][-1]
    assert "Unknown tool non_existent_tool" in last_msg["content"]


@pytest.mark.asyncio
async def test_native_action_model_unknown_tool_twice_raises_bad_output():
    r1 = ToolReply(
        text="",
        calls=[{"function": {"name": "bad_1", "arguments": {}}}],
        tier="local",
        model="qwen",
        in_tokens=10,
        out_tokens=10,
        ms=50,
    )
    r2 = ToolReply(
        text="",
        calls=[{"function": {"name": "bad_2", "arguments": {}}}],
        tier="local",
        model="qwen",
        in_tokens=10,
        out_tokens=10,
        ms=50,
    )
    gw = FakeGateway()
    gw.replies = [r1, r2]
    model = NativeActionModel(gw)
    with pytest.raises(BadOutput):
        await model.next("search", [], SAMPLE_TOOLS)


@pytest.mark.asyncio
async def test_tiered_model_uses_llm_action_model_when_native_off(tmp_path):
    st = Store(tmp_path / "d.db")
    st.set_setting("agent.native_tools", "off")

    gw = AsyncMock()
    gw.store = st
    assert await native_supported(gw) is False

    tm = TieredModel(gw, native=False)
    assert isinstance(tm._models["local"], LLMActionModel)
    assert not isinstance(tm._models["local"], NativeActionModel)


@pytest.mark.asyncio
async def test_gateway_ask_tools_writes_ledger_row(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    ledger = Ledger(st)
    budgets = AsyncMock()
    budgets.check = lambda: None
    budgets.status = lambda: {"level": "ok", "daily_pct": 0, "monthly_pct": 0}

    class FakeLocal:
        async def chat_tools(self, kind, messages, tools):
            return {
                "content": "",
                "tool_calls": [{"function": {"name": "web_search", "arguments": {"q": "hi"}}}],
                "prompt_eval_count": 42,
                "eval_count": 18,
            }

    gw = GatewayLLM(FakeLocal(), AsyncMock(), audit, ledger, budgets)
    reply = await gw.ask_tools("agent_step", [{"role": "user", "content": "hi"}], SAMPLE_TOOLS, ref="ref1")
    assert reply.calls[0]["function"]["name"] == "web_search"
    assert reply.in_tokens == 42
    assert reply.out_tokens == 18

    rows = st.conn.execute("select * from usage order by id desc").fetchall()
    assert len(rows) >= 1
    assert rows[0]["provider"] == "local"
    assert rows[0]["in_tokens"] == 42
    assert rows[0]["out_tokens"] == 18
    assert rows[0]["ref"] == "ref1"
