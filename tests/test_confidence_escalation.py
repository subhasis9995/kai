"""PD-23 / DB-R2: a shaky critic verdict triggers exactly one tier-up retry."""
import json

import pytest
from tests.test_cognition_escalation import FakeLLM

from kai.audit import Audit
from kai.cognition import Cognition
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.metacognition import CriticVerdict
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import ToolRegistry


class Critic:
    def __init__(self, verdicts):
        self.verdicts, self.calls = list(verdicts), 0

    def evaluate(self, query, draft_text="", evidence=None, draft=None):
        self.calls += 1
        return self.verdicts[min(self.calls - 1, len(self.verdicts) - 1)]


def V(unc, hall=False, refined=None):
    return CriticVerdict(approved=unc < 0.6, uncertainty=unc, critique="c", hallucination_detected=hall, refined_text=refined)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    reg = ToolRegistry()
    return reg, Executor(reg, Reviews(st, Audit(st)), Receipts(st), Audit(st), Grants(st), KillSwitch(st))


def llm():
    return FakeLLM({"local": [json.dumps({"final": "local draft"})], "claude": [json.dumps({"final": "claude answer"})]})


async def test_high_uncertainty_retries_once_on_claude(env):
    reg, ex = env
    fl, critic = llm(), Critic([V(0.9), V(0.9)])   # still shaky after the retry: no third try
    r = await Cognition(reg, ex, fl, critic=critic).run("explain x")
    assert [t for _, _, t in fl.calls].count("claude") == 1 and critic.calls == 2
    assert r.meta["escalated"] == ["claude"] and r.meta["confidence_retry"] is True
    assert "claude answer" in r.final


async def test_hallucination_triggers_retry(env):
    reg, ex = env
    fl = llm()
    r = await Cognition(reg, ex, fl, critic=Critic([V(0.1, hall=True), V(0.1)])).run("explain x")
    assert r.final == "claude answer" and r.meta["confidence_retry"] is True


async def test_confident_answer_is_not_retried(env):
    reg, ex = env
    fl = llm()
    r = await Cognition(reg, ex, fl, critic=Critic([V(0.2)])).run("explain x")
    assert r.final == "local draft" and all(t == "local" for _, _, t in fl.calls)
    assert "confidence_retry" not in (r.meta or {})


async def test_already_on_claude_is_not_retried(env):
    reg, ex = env
    fl = FakeLLM({"local": ["not json"], "claude": [json.dumps({"final": "claude answer"})]})   # escalates by itself
    critic = Critic([V(0.9)])
    r = await Cognition(reg, ex, fl, critic=critic).run("explain x")
    assert critic.calls == 1 and "confidence_retry" not in (r.meta or {})
