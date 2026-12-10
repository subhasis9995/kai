"""H-L4 / HF-11: One rerun budget per turn across freshness, critic, and confidence retries."""
import pytest
from pydantic import BaseModel

from kai.agent_loop import AgentLoop, Final, ScriptedModel
from kai.audit import Audit
from kai.cognition import Cognition
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.metacognition import CriticVerdict
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class Q(BaseModel):
    q: str = ""


class FakeCritic:
    def evaluate(self, goal, text, evidence):
        return CriticVerdict(
            approved=False,
            uncertainty=0.9,
            critique="hallucination detected",
            refined_text="",
            hallucination_detected=True,
        )


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    reg.register(Tool("web_search", "search web", Q, Risk.READ, lambda q: f"results for {q}"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return reg, ex


def test_rerun_budget_caps_total_loops_and_uses_read_risk(env, monkeypatch):
    reg, ex = env
    loop_risks = []
    orig_init = AgentLoop.__init__

    def spy_init(self, *args, **kwargs):
        loop_risks.append(kwargs.get("max_risk"))
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(AgentLoop, "__init__", spy_init)

    runs = 0

    def model_factory():
        nonlocal runs
        runs += 1
        return ScriptedModel([Final("The price is 100.")])

    cog = Cognition(
        reg,
        ex,
        llm=None,
        critic=FakeCritic(),
        model_factory=model_factory,
    )

    res = cog.run("What is the weather today in Tokyo?", max_risk=Risk.WRITE_EXTERNAL)
    assert res.status == "done"
    # Initial run (1) + at most MAX_RERUNS_PER_TURN (2) = 3 total runs
    assert runs <= 1 + cog.MAX_RERUNS_PER_TURN
    assert len(loop_risks) <= 1 + cog.MAX_RERUNS_PER_TURN
    # The first run had WRITE_EXTERNAL, but all rerun loops MUST be Risk.READ
    assert loop_risks[0] == Risk.WRITE_EXTERNAL
    for rerun_risk in loop_risks[1:]:
        assert rerun_risk == Risk.READ


@pytest.mark.asyncio
async def test_stream_yields_status_events_during_reruns(env):
    reg, ex = env

    def model_factory():
        return ScriptedModel([Final("The price is 100.")])

    cog = Cognition(
        reg,
        ex,
        llm=None,
        critic=FakeCritic(),
        model_factory=model_factory,
    )

    events = [ev async for ev in cog.stream("What is the stock price today?")]

    statuses = [e for e in events if e.get("type") == "status"]
    assert any("Checking the answer again" in s.get("text", "") for s in statuses)
