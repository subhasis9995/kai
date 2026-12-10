"""Scoped micro-agents (RT-06, PRT-08; AG-8): the Executor enforces the allowlist and the risk ceiling from `Ctx.scope`.

A disallowed tool is a DENIED observation the model can react to, never an `error` end of the run."""
import pytest
from pydantic import BaseModel

from kai.agent_loop import Act, AgentLoop, Final, ScriptedModel
from kai.agent_scope import AgentScope
from kai.audit import Audit
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry

pytestmark = pytest.mark.fast


class P(BaseModel):
    model_config = {"extra": "allow"}


RESEARCHER = AgentScope(scope_id="researcher", persona_prompt="You are a dedicated researcher.",
                        allowed_tools=frozenset({"web_search", "file_write"}), risk_ceiling=Risk.READ)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "s.db")
    audit = Audit(st)
    reg, ran = ToolRegistry(), []
    reg.register(Tool("web_search", "search web", P, Risk.READ, lambda **kw: ran.append("web_search") or "ok"))
    reg.register(Tool("file_write", "write file", P, Risk.WRITE_LOCAL, lambda **kw: ran.append("file_write") or "ok"))
    reg.register(Tool("shell_exec", "run command", P, Risk.WRITE_LOCAL, lambda **kw: ran.append("shell_exec") or "ok"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return reg, ex, ran


def test_tool_outside_the_allowlist_is_denied_by_the_executor_and_the_run_goes_on(env):
    reg, ex, ran = env
    model = ScriptedModel([Act("shell_exec", {"cmd": "rm -rf /"}), Act("web_search", {"q": "quantum"}), Final("found it")])
    res = AgentLoop(model, ex, reg, scope=RESEARCHER).run("research quantum computing")
    assert res.status == "done" and res.final == "found it"
    assert ran == ["web_search"]
    assert any(h.startswith("RESULT DENIED") and "outside this agent's scope" in h for h in res.history)


def test_tool_above_the_risk_ceiling_is_denied_even_when_allowlisted(env):
    reg, ex, ran = env
    res = AgentLoop(ScriptedModel([Act("file_write", {"path": "a.txt"}), Final("ok")]), ex, reg, scope=RESEARCHER).run("g")
    assert res.status == "done" and ran == []
    assert any("above this agent's ceiling" in h for h in res.history)


def test_executor_denies_directly_from_ctx_scope(env):
    reg, ex, ran = env
    r = ex.execute("shell_exec", {}, Ctx(scope=RESEARCHER))
    assert r.status == "denied" and r.error_code == "POLICY_DENIED" and ran == []
    assert ex.execute("web_search", {}, Ctx(scope=RESEARCHER)).status == "ok"
    assert ex.execute("shell_exec", {}, Ctx()).status == "ok"   # no scope: unchanged


def test_scope_filters_the_tool_block_and_pins_the_persona(env):
    reg, ex, _ = env
    model = ScriptedModel([Final("done")])
    AgentLoop(model, ex, reg, scope=RESEARCHER).run("search")
    assert model.seen[0][0] == "NOTE: You are a dedicated researcher."


def test_agent_scope_allowed_tool_succeeds(env):
    reg, ex, ran = env
    scope = AgentScope(scope_id="researcher", allowed_tools=frozenset({"web_search"}))
    res = AgentLoop(ScriptedModel([Act("web_search", {"q": "python"}), Final("done")]), ex, reg, scope=scope).run("search")
    assert res.status == "done" and ran == ["web_search"]


# ---- PTM-12: `strict` scopes. An empty allowlist normally means "every tool"; a strict scope turns it into "no tool".

def test_strict_scope_with_an_empty_allowlist_denies_every_tool(env):
    reg, ex, ran = env
    strict = AgentScope(scope_id="nobody", strict=True)
    r = ex.execute("web_search", {}, Ctx(scope=strict))
    assert r.status == "denied" and r.error_code == "POLICY_DENIED" and ran == []
    assert "no tools" in (r.reason or "")


def test_non_strict_scope_with_an_empty_allowlist_is_unchanged(env):
    reg, ex, ran = env
    loose = AgentScope(scope_id="anyone")
    assert loose.strict is False
    assert ex.execute("web_search", {}, Ctx(scope=loose)).status == "ok"
    assert ran == ["web_search"]


def test_strict_scope_with_tools_behaves_like_an_ordinary_allowlist(env):
    reg, ex, ran = env
    strict = AgentScope(scope_id="r", allowed_tools=frozenset({"web_search"}), strict=True)
    assert ex.execute("web_search", {}, Ctx(scope=strict)).status == "ok"
    assert ex.execute("shell_exec", {}, Ctx(scope=strict)).status == "denied"
    assert ran == ["web_search"]


def test_strict_empty_scope_offers_the_model_no_tools(env):
    reg, ex, _ = env
    names = lambda scope: {t["name"] for t in AgentLoop(ScriptedModel([Final("x")]), ex, reg, scope=scope)._tools(None)}  # noqa: E731
    assert names(AgentScope(scope_id="nobody", strict=True)) == set()
    assert {"web_search", "file_write", "shell_exec"} <= names(AgentScope(scope_id="anyone"))   # non-strict: every tool, as before


def test_strict_empty_scope_run_ends_cleanly_with_denials(env):
    reg, ex, ran = env
    model = ScriptedModel([Act("shell_exec", {"cmd": "ls"}), Final("could not")])
    res = AgentLoop(model, ex, reg, scope=AgentScope(scope_id="nobody", strict=True)).run("g")
    assert res.status == "done" and ran == []
    assert any(h.startswith("RESULT DENIED") for h in res.history)


def test_strict_survives_scope_dict_round_trip():
    from kai.agent_scope import scope_dict, scope_from
    s = AgentScope(scope_id="r", persona_prompt="p", allowed_tools=frozenset({"a"}), strict=True)
    back = scope_from(scope_dict(s))
    assert back == s and back.strict is True
    assert scope_from(scope_dict(AgentScope(scope_id="x"))).strict is False
    assert scope_from({"scope_id": "old", "allowed_tools": []}).strict is False   # a row saved before PTM-12
