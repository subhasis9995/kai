"""Plan-then-execute (DB-R1): for a long-horizon goal H1 (Claude) writes a plan, a plan critic reviews it (at most ONE revision),
and the plan is stored on a durable run in `awaiting_plan`. Nothing runs until the user approves; approval hands the plan to
Cognition as context. The plan is shown in the run view."""
import json
import re

from fastapi import APIRouter
from pydantic import BaseModel

from .errors import Validation
from .xcall import xcall


class PlanIn(BaseModel):
    goal: str
    origin: str = ""


MAX_STEPS = 10


def _parse_plan(raw) -> list[dict]:
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    steps = d.get("steps") if isinstance(d, dict) else None
    return [{"title": str(s.get("title", "")).strip()[:200]} for s in (steps if isinstance(steps, list) else [])
            if isinstance(s, dict) and str(s.get("title", "")).strip()][:MAX_STEPS]


def _parse_critique(raw) -> tuple[bool, list[str]]:
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        return True, []   # an unreadable critique is not a reason to block the plan
    return bool(d.get("ok", True)), [str(i)[:200] for i in d.get("issues", []) if str(i).strip()][:5]


class PlanFlow:
    KIND = "plan"

    def __init__(self, runs, cognition, ask):
        """`ask(kind, prompt) -> str` is H1 (kinds: plan, plan_critic)."""
        self.runs, self.cog, self.ask = runs, cognition, ask

    async def _plan(self, goal, issues=None) -> list[dict]:
        prompt = (f"Goal: {goal}\n\nWrite a short numbered plan (3-8 concrete steps, each checkable, the last one verifies the result) as JSON "
                  '{"steps": [{"title": "..."}]}.')
        if issues:
            prompt += "\n\nA reviewer found these problems with the previous plan; fix them:\n- " + "\n- ".join(issues)
        return _parse_plan(await xcall(self.ask, "plan", prompt))

    async def propose(self, goal: str, origin: str = "") -> dict:
        goal = (goal or "").strip()
        if not goal:
            raise Validation("A plan needs a goal.")
        steps = await self._plan(goal)
        if not steps:
            raise Validation("The planner did not return a usable plan.", "Try again or rephrase the goal.")
        ok, issues = _parse_critique(await xcall(self.ask, "plan_critic",
                                                  f"Goal: {goal}\nPlan:\n" + "\n".join(f"{i}. {s['title']}" for i, s in enumerate(steps, 1)) +
                                                  '\n\nIs this plan specific, complete and verifiable? Reply JSON {"ok": true|false, "issues": ["..."]}.'))
        revised = False
        if not ok:   # exactly one revision; the revised plan is not critiqued again
            better = await self._plan(goal, issues)
            if better:
                steps, revised = better, True
        plan = {"steps": steps, "revised": revised, "issues": issues, "status": "proposed"}
        rid = await xcall(self.runs.create, self.KIND, goal, status="awaiting_plan", origin=origin, plan=json.dumps(plan))
        return {"run_id": rid, **plan}

    def _load(self, rid):
        r = self.runs.get(rid)
        if r["kind"] != self.KIND or r["status"] != "awaiting_plan" or not r["plan"]:
            raise Validation("This plan was already decided.")
        return r

    async def approve(self, rid: str, wait: bool = True) -> dict:
        """Approve and run. `wait=False` (the API) returns at once with the run `running`; progress shows in the run view."""
        r = await xcall(self._load, rid)
        plan = {**r["plan"], "status": "approved"}
        await xcall(self.runs.update, rid, status="running", plan=json.dumps(plan))
        if wait:
            return await self._execute(rid, r["goal"], plan)
        self.runs.spawn_task(rid, self._execute(rid, r["goal"], plan), name=f"plan-{rid}")
        return {"run_id": rid, "status": "running"}

    async def _execute(self, rid, goal, plan) -> dict:
        hist = ["user: Follow this approved plan step by step, checking each result before moving on:\n" +
                "\n".join(f"{i}. {s['title']}" for i, s in enumerate(plan["steps"], 1))]
        try:
            res = await self.cog.run(goal, history=hist)
            status, final = res.status, res.final
        except Exception:  # noqa: BLE001 - a run must always end in a recorded state
            status, final = "error", "The plan run failed unexpectedly."
        await xcall(self.runs.update, rid, status=status, final=final)
        return {"run_id": rid, "status": status, "final": final}

    async def reject(self, rid: str) -> dict:
        r = await xcall(self._load, rid)
        await xcall(self.runs.update, rid, status="cancelled", plan=json.dumps({**r["plan"], "status": "rejected"}))
        return {"run_id": rid, "status": "cancelled"}


def make_plans_api(flow: PlanFlow, audit):
    r = APIRouter()

    @r.post("/api/plans")
    async def propose(b: PlanIn):
        out = await flow.propose(b.goal, b.origin)
        audit.record("user", "plan.propose", out["run_id"], meta={"steps": len(out["steps"]), "revised": out["revised"]})
        return out

    @r.post("/api/plans/{rid}/approve")
    async def approve(rid: str):
        audit.record("user", "plan.approve", rid)
        return await flow.approve(rid, wait=False)

    @r.post("/api/plans/{rid}/reject")
    async def reject(rid: str):
        audit.record("user", "plan.reject", rid)
        return await flow.reject(rid)

    return r
