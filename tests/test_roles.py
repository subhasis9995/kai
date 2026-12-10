"""PD-61 / DB-R3: role sub-agents - scoped Cognition instances that cannot reach out-of-role tools, run as durable runs."""
import pytest
from pydantic import BaseModel

from kai.agent_loop import Act, Final, ScriptedModel
from kai.audit import Audit
from kai.cognition import Cognition
from kai.errors import Validation
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.roles import ROLES, RoleRuns, role_registry
from kai.runs import RunStore
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class Q(BaseModel):
    q: str = ""


class Mail(BaseModel):
    to: str = ""


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg, sent = ToolRegistry(), []
    reg.register(Tool("web_search", "s", Q, Risk.READ, lambda q="": "results"))
    reg.register(Tool("recall_memory", "m", Q, Risk.READ, lambda q="": "memories"))
    reg.register(Tool("computer_run", "r", Q, Risk.WRITE_LOCAL, lambda q="": "ran"))
    reg.register(Tool("mail_send", "send", Mail, Risk.READ, lambda to="": sent.append(to) or "sent"))   # READ on purpose: scope, not risk, must stop it
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return st, reg, ex, sent


def test_role_registry_holds_only_the_roles_tools(env):
    st, reg, ex, sent = env
    assert {t.name for t in role_registry(reg, "researcher").list()} == {"web_search", "recall_memory"}
    assert {t.name for t in role_registry(reg, "coder").list()} == {"computer_run", "recall_memory"}
    assert role_registry(reg, "reviewer").has("mail_send") is False
    with pytest.raises(Validation):
        role_registry(reg, "wizard")
    assert set(ROLES) == {"researcher", "coder", "reviewer"}


async def test_scoped_cognition_cannot_reach_out_of_role_tools_even_if_it_tries(env):
    st, reg, ex, sent = env
    seen = []

    class Spy(ScriptedModel):
        async def next(self, goal, history, tools):
            seen.append({t["name"] for t in tools})
            return await super().next(goal, history, tools)
    model = Spy([Act("mail_send", {"to": "boss@x.example"}), Final("done")])
    runs = RoleRuns(RunStore(st), Cognition(reg, ex, llm=None, model_factory=lambda: model), reg)
    out = await runs.run("researcher", "email my boss the findings")
    assert sent == []                                     # the call was refused, not executed
    assert "mail_send" not in seen[0] and seen[0] >= {"web_search", "recall_memory"}
    assert out["status"] == "done"
    run = runs.runs.get(out["run_id"])
    assert run["kind"] == "role" and run["origin"] == "role:researcher" and run["goal"] == "email my boss the findings"
    assert any("not available to the researcher" in h for h in run["history"])


async def test_researcher_cannot_write_and_coder_can(env):
    st, reg, ex, sent = env
    for role, expect in (("researcher", "ran"), ("coder", "ran")):
        model = ScriptedModel([Act("computer_run", {"q": "ls"}), Final("ok")])
        runs = RoleRuns(RunStore(st), Cognition(reg, ex, llm=None, model_factory=lambda m=model: m), reg)
        out = await runs.run(role, "list files")
        hist = " ".join(runs.runs.get(out["run_id"])["history"])
        assert (expect in hist) == (role == "coder")


async def test_unknown_role_is_rejected_before_any_run(env):
    st, reg, ex, sent = env
    runs = RoleRuns(RunStore(st), Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("x")])), reg)
    with pytest.raises(Validation):
        await runs.run("wizard", "do magic")
    assert runs.runs.list("role") == []


async def test_roles_api_starts_a_background_run(env):
    import asyncio

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from kai.errors import install_handlers
    from kai.roles import make_roles_api
    st, reg, ex, sent = env
    rr = RoleRuns(RunStore(st), Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("found it")])), reg)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_roles_api(rr, Audit(st)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/roles/researcher/run", json={"goal": "find x"})
        assert r.status_code == 202
        rid = r.json()["run_id"]
        for _ in range(50):
            if rr.runs.get(rid)["status"] == "done":
                break
            await asyncio.sleep(0.02)
        assert rr.runs.get(rid)["final"] == "found it"
        assert (await c.post("/api/roles/wizard/run", json={"goal": "x"})).status_code == 400
