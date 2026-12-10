"""Tests for deterministic loop stall & oscillation circuit breaker (RT-02, PRT-02)."""
import pytest

from kai.agent_loop import Act, AgentLoop, Final, ScriptedModel
from kai.executor import ExecResult
from kai.tools_registry import Risk, Tool, ToolRegistry

pytestmark = pytest.mark.fast


class FakeExecutor:
    def __init__(self, outcomes: dict | None = None):
        self.outcomes = outcomes or {}
        self.calls = []

    async def execute(self, tool, args, ctx=None, tracker=None):
        self.calls.append((tool, args))
        return self.outcomes.get(tool, ExecResult("ok", "success"))


from pydantic import BaseModel


class DummyParams(BaseModel):
    model_config = {"extra": "allow"}

def test_repeated_failure_circuit_breaker():
    # An action that fails twice in a row must halt as stalled (AG-3: closed status set), detail in reason
    script = [
        Act("broken_tool", {"arg": 1}),
        Act("broken_tool", {"arg": 1}),
        Act("broken_tool", {"arg": 1}),
    ]
    reg = ToolRegistry()
    reg.register(Tool("broken_tool", "a failing tool", DummyParams, Risk.READ, lambda **kw: None))
    ex = FakeExecutor(outcomes={"broken_tool": ExecResult("error", "connection refused")})
    loop = AgentLoop(ScriptedModel(script), ex, reg, max_steps=10)

    res = loop.run("fix the server")
    assert res.status == "stalled" and "repeated failure" in res.reason
    assert len(ex.calls) == 2
    assert "broken_tool" in res.final


def test_oscillation_circuit_breaker():
    # A-B-A-B alternating oscillation must halt as stalled with reason "oscillation"
    script = [
        Act("tool_a", {"x": 1}),
        Act("tool_b", {"y": 2}),
        Act("tool_a", {"x": 1}),
        Act("tool_b", {"y": 2}),
        Act("tool_a", {"x": 1}),
    ]
    reg = ToolRegistry()
    reg.register(Tool("tool_a", "tool a", DummyParams, Risk.READ, lambda **kw: None))
    reg.register(Tool("tool_b", "tool b", DummyParams, Risk.READ, lambda **kw: None))
    ex = FakeExecutor()
    loop = AgentLoop(ScriptedModel(script), ex, reg, max_steps=10)

    res = loop.run("solve problem")
    assert res.status == "stalled" and res.reason == "oscillation"
    assert len(ex.calls) <= 4


def test_progressive_actions_not_halted():
    # Diverse progressive actions must not be halted
    script = [
        Act("tool_a", {"x": 1}),
        Act("tool_b", {"y": 1}),
        Act("tool_a", {"x": 2}),
        Act("tool_b", {"y": 2}),
        Final("done successfully"),
    ]
    reg = ToolRegistry()
    reg.register(Tool("tool_a", "tool a", DummyParams, Risk.READ, lambda **kw: None))
    reg.register(Tool("tool_b", "tool b", DummyParams, Risk.READ, lambda **kw: None))
    ex = FakeExecutor()
    loop = AgentLoop(ScriptedModel(script), ex, reg, max_steps=10)

    res = loop.run("solve problem")
    assert res.status == "done"
    assert res.final == "done successfully"
