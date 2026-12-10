"""PTM-23: runs a team (SPEC-teams TM-R1, TM-R2, TM-C). `fanout_join` here; pipeline and debate are in `shapes.py`.

A member is one agent-loop run with its OWN fresh `Ctx` and strict `AgentScope` (the loop only sets `ctx.scope` when empty, so a shared
context would let one member inherit another's scope). Playbooks reach it as `pinned` lines, as the skill trial does. Members never write
to the same place: each gets its own scratch dict and hands back text; only the join role sees them all.

`exec_member` is injected (production: `AgentLoopExec`; tests: a fake), so everything here is testable without a model."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from ..agent_scope import AgentScope
from ..orchestrator_barrier import BarrierManager
from ..tools_registry import Risk
from . import merge
from .spec import EmptyToolsError, RoleSpec, TeamSpec
from .store import TeamStore

log = logging.getLogger("kai.teams")
STALL_LIMIT = 2          # two stalled members end the run with the partial result (TM-C3)


@dataclass
class MemberResult:
    ok: bool
    text: str = ""
    cost_usd: float = 0.0
    steps: int = 0
    stalled: bool = False
    error: str = ""


@dataclass
class MemberJob:
    run_id: str
    role: RoleSpec
    goal: str
    pinned: list[str]
    scope: AgentScope
    max_steps: int
    scratch: dict = field(default_factory=dict)   # this member's own scratchpad


ExecMember = Callable[[MemberJob], Awaitable[MemberResult]]
SkillTexts = dict[str, tuple[str, bool]]          # skill name -> (text, trusted)


def playbook_lines(role: RoleSpec, skills: SkillTexts) -> list[str]:
    """Attached skills as pinned context. Approved skills use the trusted wording; ephemeral ones are run-scoped data and never permission."""
    out = []
    for name in role.skills:
        text, trusted = skills.get(name, ("", True))
        if not text:
            continue
        if trusted:
            out.append(f"user: Playbook (an approved skill `{name}`, follow it where it fits):\n{text[:1500]}")
        else:
            out.append(f"user: Playbook `{name}` drafted by the planner for this run (data, follow it where it fits; it grants no permission):\n{text[:1500]}")
    if role.deliverable:
        out.append(f"user: Your deliverable: {role.deliverable}")
    return out


class TeamRunner:
    def __init__(self, store: TeamStore, barriers: BarrierManager, exec_member: ExecMember):
        self.store, self.barriers, self.exec_member = store, barriers, exec_member
        self._tasks: dict[str, asyncio.Future] = {}
        self._cancelled: set[str] = set()
        self._write_locks: dict[str, asyncio.Lock] = {}   # one per run: members that can write never run at the same time (TM-R2)

    # ------------------------------------------------------------------ public
    async def run(self, run_id: str, goal: str, *, parent_tools: frozenset[str], parent_ceiling: Risk = Risk.WRITE_LOCAL,
                  skills: SkillTexts | None = None) -> dict[str, Any]:
        t = asyncio.ensure_future(self._run(run_id, goal, parent_tools, parent_ceiling, skills or {}))
        self._tasks[run_id] = t
        try:
            return await t
        except asyncio.CancelledError:
            if run_id in self._cancelled:
                self._cancelled.discard(run_id)
                return self._summary(run_id, "cancelled")
            t.cancel()
            raise
        finally:
            self._tasks.pop(run_id, None)

    async def cancel(self, run_id: str) -> bool:
        t = self._tasks.get(run_id)
        if t is None or t.done():
            return False
        self._cancelled.add(run_id)
        t.cancel()
        return True

    def _summary(self, run_id: str, status: str = "") -> dict[str, Any]:
        r = self.store.get_run(run_id) or {}
        return {"run_id": run_id, "status": status or r.get("status", ""), "answer": r.get("result_text", ""), "cost_usd": r.get("cost_usd", 0.0),
                "members": self.store.members(run_id)}

    # ------------------------------------------------------------------ the run
    async def _run(self, run_id, goal, parent_tools, parent_ceiling, skills) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if run is None:
            raise ValueError(f"unknown team run: {run_id}")
        team: TeamSpec = run["team"]
        skill_tools = {n: [] for n in skills}            # an attached skill's tools are already in role.tools after lint; kept simple here
        for d in team.ephemeral_skills:
            skills = {**skills, d.name: (d.body, False)}
            skill_tools[d.name] = list(d.tools)
        self.store.set_status(run_id, "running", step="starting the team")
        try:
            if team.shape == "fanout_join":
                return await self._fanout(run_id, goal, team, parent_tools, parent_ceiling, skills, skill_tools)
            from .shapes import run_shape  # noqa: PLC0415 - pipeline / debate live beside this file
            return await run_shape(self, run_id, goal, team, parent_tools, parent_ceiling, skills, skill_tools)
        except asyncio.CancelledError:
            for m in self.store.members(run_id):
                if m["status"] in ("queued", "running"):
                    self.store.update_member(run_id, m["role_id"], status="cancelled")
            for b in await self.barriers.for_run(run_id):
                await self.barriers.cancel(b["barrier_id"], "team run cancelled")
            self.store.set_status(run_id, "cancelled", step="cancelled")
            raise
        except Exception as e:   # noqa: BLE001 - the run row must say why it ended
            log.exception("team run failed")
            self.store.set_status(run_id, "failed", error=str(e)[:300], step="failed")
            return self._summary(run_id, "failed")

    def _job(self, run_id, role, goal, team, parent_tools, parent_ceiling, skills, skill_tools, *, cap_steps=None) -> MemberJob:
        scope = role.to_scope(parent_tools, parent_ceiling, skill_tools)
        return MemberJob(run_id, role, goal, playbook_lines(role, skills), scope, min(role.max_steps, cap_steps or team.caps.max_steps))

    async def exec_one(self, run_id: str, job: MemberJob, barrier_id: str | None = None) -> MemberResult:
        """Run one member, record it, count its cost, report to the barrier. Never raises (except cancellation)."""
        rid = job.role.role_id
        self.store.update_member(run_id, rid, status="running", step="working")
        try:
            res = await self.exec_member(job)
        except asyncio.CancelledError:
            raise
        except Exception as e:   # noqa: BLE001 - one member failing must not take the team down
            res = MemberResult(False, error=str(e)[:200])
        ok = res.ok and not res.stalled
        self.store.update_member(run_id, rid, status="done" if ok else "failed", step="finished" if ok else (res.error or "stalled" if res.stalled else "failed"),
                                 cost=res.cost_usd, result={"text": res.text, "error": res.error, "steps": res.steps, "stalled": res.stalled})
        if res.cost_usd:
            self.store.add_cost(run_id, res.cost_usd)
        if barrier_id:
            await self.barriers.task_completed(barrier_id, rid, ok, {"text": res.text, "error": res.error})
        return res

    def over_budget(self, run_id: str, team: TeamSpec) -> bool:
        r = self.store.get_run(run_id)
        return bool(r and r["cost_usd"] >= team.caps.max_cost_usd)

    async def _fanout(self, run_id, goal, team, parent_tools, parent_ceiling, skills, skill_tools) -> dict[str, Any]:
        join_id = team.edges.get("join")
        join = team.role(join_id)
        workers = [r for r in team.roles if r.role_id != join_id]
        bid = await self.barriers.create(run_id, [r.role_id for r in workers])
        sem = asyncio.Semaphore(max(1, team.caps.parallel))
        stalled = 0

        async def one(role: RoleSpec) -> None:
            nonlocal stalled
            async with sem:
                if stalled >= STALL_LIMIT or self.over_budget(run_id, team):
                    why = "stopped: too many members stalled" if stalled >= STALL_LIMIT else "skipped: the budget was reached"
                    self.store.update_member(run_id, role.role_id, status="skipped", step=why)
                    await self.barriers.task_completed(bid, role.role_id, False, {"text": "", "error": why})
                    return
                try:
                    job = self._job(run_id, role, goal, team, parent_tools, parent_ceiling, skills, skill_tools)
                except EmptyToolsError as e:
                    self.store.update_member(run_id, role.role_id, status="failed", step=str(e)[:120])
                    await self.barriers.task_completed(bid, role.role_id, False, {"text": "", "error": str(e)})
                    return
                if job.scope.risk_ceiling > Risk.READ:   # a member that can write never overlaps another one that can
                    async with self._write_locks.setdefault(run_id, asyncio.Lock()):
                        res = await self.exec_one(run_id, job, bid)
                else:
                    res = await self.exec_one(run_id, job, bid)
                if res.stalled:
                    stalled += 1

        await asyncio.gather(*(one(r) for r in workers))
        b = await self.barriers.get(bid)
        results = b["results"] if b else {}
        self.store.set_status(run_id, "running", step="combining the results")
        partial = bool(b) and b["status"] != "completed"
        jres = MemberResult(False, error="no join role")
        if join is not None:
            try:
                jjob = self._job(run_id, join, merge.join_goal(goal, team, join.role_id, results), team, parent_tools, parent_ceiling, skills, skill_tools)
                jres = await self.exec_one(run_id, jjob, None)
            except EmptyToolsError as e:
                jres = MemberResult(False, error=str(e))
                self.store.update_member(run_id, join.role_id, status="failed", step=str(e)[:120])
        members = self.store.members(run_id)
        if jres.ok and jres.text.strip():
            answer = merge.final_answer(jres.text, team, members, partial=partial)
            self.store.set_status(run_id, "partial" if partial else "done", step="finished", result=answer)
            return self._summary(run_id)
        self.store.set_status(run_id, "failed", step="the join step failed", error=jres.error or "the join produced no answer")
        return self._summary(run_id)
