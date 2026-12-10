"""PD-60 / DB-R1: plan-then-execute. H1 writes a plan, a critic reviews it (max one revision), the plan is stored on the
run, and nothing runs until the user approves it."""
import json

import pytest

from kai.errors import Validation
from kai.planning import PlanFlow
from kai.runs import RunStore
from kai.store import Store

GOOD = json.dumps({"steps": [{"title": "Search flights Pune to Delhi"}, {"title": "Compare prices"}, {"title": "Ask which one to book"}]})
WEAK = json.dumps({"steps": [{"title": "Do it"}]})


class Cog:
    def __init__(self):
        self.calls = []

    async def run(self, goal, ctx=None, *, history=None, **kw):
        self.calls.append((goal, history))

        class R:
            status, final = "done", "booked"
        return R()


def mk(tmp_path, script):
    st = Store(tmp_path / "d.db")
    calls = []

    async def ask(kind, prompt):
        calls.append((kind, prompt))
        v = script[kind]
        return v.pop(0) if isinstance(v, list) else v
    cog = Cog()
    return PlanFlow(RunStore(st), cog, ask), cog, calls


async def test_good_plan_is_stored_and_nothing_runs_before_approval(tmp_path):
    pf, cog, calls = mk(tmp_path, {"plan": GOOD, "plan_critic": json.dumps({"ok": True, "issues": []})})
    p = await pf.propose("book a flight to Delhi next week")
    run = pf.runs.get(p["run_id"])
    assert run["status"] == "awaiting_plan" and run["plan"]["status"] == "proposed" and len(run["plan"]["steps"]) == 3
    assert run["plan"]["revised"] is False and cog.calls == []
    assert [k for k, _ in calls] == ["plan", "plan_critic"]


async def test_weak_plan_is_revised_exactly_once(tmp_path):
    script = {"plan": [WEAK, GOOD], "plan_critic": [json.dumps({"ok": False, "issues": ["too vague", "no verification step"]}),
                                                      json.dumps({"ok": False, "issues": ["still not perfect"]})]}
    pf, cog, calls = mk(tmp_path, script)
    p = await pf.propose("do the quarterly tax filing")
    plan = pf.runs.get(p["run_id"])["plan"]
    assert plan["revised"] is True and len(plan["steps"]) == 3          # the revision was used
    assert [k for k, _ in calls] == ["plan", "plan_critic", "plan"]       # no second critique, no third plan
    assert "too vague" in calls[2][1]                                      # critic issues fed the revision
    assert plan["issues"] == ["too vague", "no verification step"]


async def test_approve_runs_steps_with_the_plan_as_context(tmp_path):
    pf, cog, _ = mk(tmp_path, {"plan": GOOD, "plan_critic": json.dumps({"ok": True, "issues": []})})
    p = await pf.propose("book a flight")
    out = await pf.approve(p["run_id"])
    assert out["status"] == "done" and out["final"] == "booked"
    goal, hist = cog.calls[0]
    assert goal == "book a flight" and any("Search flights" in h for h in hist)
    assert pf.runs.get(p["run_id"])["plan"]["status"] == "approved"
    with pytest.raises(Validation):
        await pf.approve(p["run_id"])   # only once


async def test_reject_cancels_without_running(tmp_path):
    pf, cog, _ = mk(tmp_path, {"plan": GOOD, "plan_critic": json.dumps({"ok": True, "issues": []})})
    p = await pf.propose("book a flight")
    await pf.reject(p["run_id"])
    run = pf.runs.get(p["run_id"])
    assert run["status"] == "cancelled" and run["plan"]["status"] == "rejected" and cog.calls == []


async def test_unusable_plan_is_a_clean_error_and_no_run(tmp_path):
    pf, cog, _ = mk(tmp_path, {"plan": "garbage", "plan_critic": "{}"})
    with pytest.raises(Validation):
        await pf.propose("something long")
    assert pf.runs.list("plan") == []


async def test_plans_api_propose_approve_in_background(tmp_path):
    import asyncio

    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from kai.audit import Audit
    from kai.errors import install_handlers
    from kai.planning import make_plans_api
    pf, cog, _ = mk(tmp_path, {"plan": GOOD, "plan_critic": json.dumps({"ok": True, "issues": []})})
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_plans_api(pf, Audit(pf.runs.st)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        p = (await c.post("/api/plans", json={"goal": "book a flight"})).json()
        assert p["status"] == "proposed" and cog.calls == []
        assert (await c.post(f"/api/plans/{p['run_id']}/approve")).json()["status"] == "running"
        for _ in range(50):
            if pf.runs.get(p["run_id"])["status"] == "done":
                break
            await asyncio.sleep(0.02)
        assert pf.runs.get(p["run_id"])["final"] == "booked" and len(cog.calls) == 1
        assert (await c.post(f"/api/plans/{p['run_id']}/approve")).status_code == 400
