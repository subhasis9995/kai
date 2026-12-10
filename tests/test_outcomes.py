"""PD-22 / DB-L2: outcome memory - every run leaves a procedural row; low success rates reach the next prompt."""
import pytest
from pydantic import BaseModel

from kai.agent_loop import Act, Final, ScriptedModel
from kai.audit import Audit
from kai.cognition import Cognition
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.memory_cortex import MemoryCortex
from kai.outcomes import OutcomeMemory, condition_key
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class Q(BaseModel):
    q: str = ""


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    reg.register(Tool("flaky_site", "read", Q, Risk.READ, lambda q: "meh"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return reg, ex, MemoryCortex(st)


def test_condition_key_is_stable_and_coarse():
    assert condition_key("Book a flight to Delhi, please") == condition_key("book flight Mumbai") == "book flight"
    assert condition_key("") == "general"


def test_record_and_success_rate(env):
    _, _, cx = env
    om = OutcomeMemory(cx)
    for o in ("success", "failure", "failure", "failure"):
        om.record("flaky_site", "book flight", o, tier="local")
    assert om.success_rate("flaky_site", "book flight") == (0.25, 4)
    assert om.success_rate("other", "book flight") == (None, 0)
    row = cx.recall("flaky_site", kinds="procedural")[0]
    assert "tier=local" in row["context"]


def test_warnings_need_enough_samples(env):
    _, _, cx = env
    om = OutcomeMemory(cx)
    om.record("flaky_site", "book flight", "failure")
    om.record("flaky_site", "book flight", "failure")
    assert om.warnings("book a flight") == []
    om.record("flaky_site", "book flight", "failure")
    assert "flaky_site" in om.warnings("book a flight")[0]


async def test_three_failures_appear_in_next_prompt(env):
    reg, ex, cx = env
    om = OutcomeMemory(cx)
    act = Act("flaky_site", {"q": "x"})
    for _ in range(3):   # same action x3 -> stalled -> failure
        cog = Cognition(reg, ex, llm=None, outcomes=om, model_factory=lambda: ScriptedModel([act, act, act, act]))
        r = await cog.run("book a flight to Delhi")
        assert r.status == "stalled"
    model = ScriptedModel([Final("ok")])
    await Cognition(reg, ex, llm=None, outcomes=om, model_factory=lambda: model).run("book a flight to Mumbai")
    assert any("flaky_site" in line and "failed" in line for line in model.seen[0])


async def test_success_recorded_per_tool(env):
    reg, ex, cx = env
    om = OutcomeMemory(cx)
    await Cognition(reg, ex, llm=None, outcomes=om,
                    model_factory=lambda: ScriptedModel([Act("flaky_site", {"q": "a"}), Final("ok")])).run("look up weather today")
    assert om.success_rate("flaky_site", condition_key("look up weather today")) == (1.0, 1)
