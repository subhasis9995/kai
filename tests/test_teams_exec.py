"""PTM-25/26: a real AgentLoop member is confined to its scope and its model calls are ledgered under run:role."""
import asyncio
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from kai.audit import Audit
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.teams.exec import AgentLoopExec, ledger_cost
from kai.teams.runner import MemberJob
from kai.teams.spec import RoleSpec
from kai.tools_registry import Risk, Tool, ToolRegistry
from kai.usage import Ledger as UsageLedger

pytestmark = pytest.mark.fast


class P(BaseModel):
    model_config = {"extra": "allow"}


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "s.db")
    audit, ran = Audit(st), []
    reg = ToolRegistry()
    reg.register(Tool("web_search", "search", P, Risk.READ, lambda **kw: ran.append("web_search") or "found"))
    reg.register(Tool("shell_exec", "shell", P, Risk.WRITE_LOCAL, lambda **kw: ran.append("shell_exec") or "ok"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return st, reg, ex, ran


class FakeLLM:
    """Replies with scripted JSON actions and records usage in the real ledger under the given ref."""
    def __init__(self, st, script):
        self.script, self.ledger, self.calls = list(script), UsageLedger(st), []

    async def ask(self, kind, prompt, *, tier=None, ref="", feature="", **kw):
        self.calls.append({"tier": tier, "ref": ref, "feature": feature})
        self.ledger.record("claude", "m", kind, 10, 5, external=True, cost_usd=0.03, ref=ref, feature=feature)
        return SimpleNamespace(text=self.script.pop(0))


def job(role, scope_tools=("web_search",), ceiling=Risk.READ):
    from kai.agent_scope import AgentScope
    return MemberJob("tr_1", role, "find facts", ["user: Your deliverable: notes"], AgentScope(role.role_id, "be careful", frozenset(scope_tools), ceiling, strict=True), 6)


def test_member_runs_tools_inside_scope_denied_outside_and_cost_is_ledgered(env):
    st, reg, ex, ran = env
    llm = FakeLLM(st, ['{"tool":"shell_exec","args":{"cmd":"ls"}}', '{"tool":"web_search","args":{"q":"x"}}', '{"final":"the facts"}'])
    role = RoleSpec.from_dict({"role_id": "researcher", "tier": "H1"})
    res = asyncio.run(AgentLoopExec(llm, ex, reg, st)(job(role)))
    assert res.ok and res.text == "the facts" and ran == ["web_search"]            # shell_exec was outside the scope
    assert {c["ref"] for c in llm.calls} == {"tr_1:researcher"} and llm.calls[0]["tier"] == "claude"
    assert res.cost_usd == pytest.approx(0.09) and ledger_cost(st, "tr_1:researcher") == pytest.approx(0.09)
    assert ledger_cost(st, "tr_1:other") == 0.0


def test_tier_maps_to_gateway_tiers_and_a_stalled_member_is_reported(env):
    st, reg, ex, _ = env
    llm = FakeLLM(st, ['{"tool":"web_search","args":{"q":"same"}}'] * 12)
    role = RoleSpec.from_dict({"role_id": "r", "tier": "L"})
    res = asyncio.run(AgentLoopExec(llm, ex, reg, st)(job(role)))
    assert llm.calls[0]["tier"] == "local" and not res.ok and res.stalled
