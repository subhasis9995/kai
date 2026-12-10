"""PTM-34/35/50/51/53: the team service - gate, plan, (approval), run in the background, learn, report.

One door for starting teams (chat, tool, REST). A run is a durable `team_run` row with member rows, shown on the work board; the chat that
asked gets the plan (when you must say yes), then the result."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..tools_registry import INTERNAL_TAG, Risk
from . import learning, orchestrate
from .gate import decide_gate
from .lint import lint_team, needs_approval
from .orchestrate import MIN_MEMBERS
from .planner import Plan, TeamPlanner, estimate_usd, skill_tools_of
from .playbooks import MAX_TASK_IN_PERSONA
from .runner import SkillTexts, TeamRunner
from .spec import CREATION_PREFIXES, Caps, RoleSpec, TeamSpec
from .store import TERMINAL_RUN, TeamStore

log = logging.getLogger("kai.teams")


@dataclass
class Started:
    kind: str                 # single | awaiting_plan | started | refused
    message: str = ""
    run_id: str = ""
    plan: Plan | None = None
    extra: dict = field(default_factory=dict)


class TeamService:
    def __init__(self, store: TeamStore, runner: TeamRunner, planner: TeamPlanner, *, registry, catalog_fn, skills_lib=None, agents_lib=None, audit=None,
                 on_start=None, on_finish=None, ceiling: Risk = Risk.WRITE_LOCAL):
        self.store, self.runner, self.planner, self.registry, self.catalog_fn = store, runner, planner, registry, catalog_fn
        self.skills_lib, self.agents_lib, self.audit = skills_lib, agents_lib, audit
        self.on_start, self.on_finish, self.ceiling = on_start, on_finish, ceiling
        self._bg: dict[str, asyncio.Task] = {}

    # ------------------------------------------------------------------ the parent turn
    def parent_tools(self) -> frozenset[str]:
        """What the starting chat turn has: every registered tool that is not code-only and not a creation/team tool (TM-I7)."""
        names = set()
        for t in self.registry.list():
            if INTERNAL_TAG in (getattr(t, "tags", ()) or ()) or t.name.startswith(CREATION_PREFIXES):
                continue
            names.add(t.name)
        return frozenset(names)

    def skill_team(self, name: str) -> str:
        """PTM-54: the playbook a saved skill runs as (its `team:` front matter), or '' when it is an ordinary skill."""
        if self.skills_lib is None or not name:
            return ""
        try:
            from ..onebrain.catalog import _front  # noqa: PLC0415
            fm, _ = _front(self.skills_lib.read_skill(name.split(":", 1)[-1]))
        except Exception:  # noqa: BLE001 - a skill that cannot be read is an ordinary one
            return ""
        team = (fm.get("team") or "").strip()
        return team if team in self.planner.pbs.names() else ""

    def skill_texts(self) -> SkillTexts:
        out: SkillTexts = {}
        for c in self.catalog_fn().all(healthy_only=True):
            if c.kind == "skill":
                out[c.name.split(":", 1)[1]] = (c.body, True)
        return out

    def _audit(self, action: str, run_id: str, **meta) -> None:
        if self.audit is not None:
            with contextlib.suppress(Exception):
                self.audit.record("user", f"team.{action}", run_id, meta=meta)

    # ------------------------------------------------------------------ start / approve / cancel
    async def start(self, task: str, chat_id: str = "", *, forced: bool | None = None, owned_job: str = "", playbook: str = "") -> Started:
        gate = decide_gate(task, forced=forced, owned_job=owned_job)
        if playbook and gate.mode == "team":
            gate.playbook = playbook      # a skill with `team:` names its playbook (PTM-54)
        if gate.mode == "single":
            return Started("single", f"One agent is enough here ({gate.reason}). Say `/team {task[:60]}` if you still want a team.")
        plan = await self.planner.plan(task, parent_tools=self.parent_tools(), parent_ceiling=self.ceiling, hint=gate.playbook)
        if plan.mode != "team" or plan.team is None:
            return Started("single", plan.reason, plan=plan)
        approval = plan.approval
        rid = self.store.create_run(chat_id, task, plan.team, "awaiting_plan" if approval else "running")
        self._audit("plan", rid, source=plan.team.source, agents=len(plan.team.roles), approval=approval)
        if approval:
            self.store.set_status(rid, "awaiting_plan", step="waiting for your yes")
            await self._notify(self.on_start, rid)
            return Started("awaiting_plan", f"This plan needs your yes first: {approval}.", rid, plan)
        self._spawn(rid, task)
        await self._notify(self.on_start, rid)
        return Started("started", "", rid, plan)

    async def start_solo(self, role_id: str, task: str, chat_id: str = "") -> Started:
        """PTM-82: run ONE saved agent on a task as a real one-member team run (same scope, caps, work board and approval rule as any team)."""
        base = self.planner.pbs.role(role_id)
        if base is None:
            return Started("refused", f"There is no live agent called `{role_id}`. A draft has to be approved first; you can still try it.")
        role = RoleSpec.from_dict({**base.to_dict(), "base_id": role_id})
        role.persona_prompt = role.persona_prompt.replace("{task}", task[:MAX_TASK_IN_PERSONA])
        role.deliverable = role.deliverable.replace("{task}", task[:MAX_TASK_IN_PERSONA])
        if role.pattern != "single":
            members, missing = [], []
            for mid in role.members:
                m = self.planner.pbs.role(mid)
                (members if m is not None else missing).append(m if m is not None else mid)
            if missing or len(members) < MIN_MEMBERS[role.pattern]:
                return Started("refused", f"`{role_id}` calls agents that are not live: {', '.join(missing) or 'it needs more members'}. Approve or fix them first.")
            team = orchestrate.team_for(role, members, task, source=f"agent:{role_id}")
        else:
            team = TeamSpec(f"t_{uuid.uuid4().hex[:8]}", role.title, "pipeline", [role], {"order": [role_id]}, Caps(max_agents=1), f"solo:{role_id}")
        cat = self.catalog_fn()
        rep = lint_team(team, cat, parent_tools=self.parent_tools(), parent_ceiling=self.ceiling, skill_tools=skill_tools_of(cat), hard=self.planner.hard)
        if not rep.ok:
            return Started("refused", "That agent cannot run here: " + "; ".join(f.message for f in rep.errors[:3]))
        approval = needs_approval(team, estimate_usd(team), hard=self.planner.hard)
        rid = self.store.create_run(chat_id, task, team, "awaiting_plan" if approval else "running")
        self._audit("solo", rid, role=role_id, approval=bool(approval))
        if approval:
            self.store.set_status(rid, "awaiting_plan", step="waiting for your yes")
            await self._notify(self.on_start, rid)
            return Started("awaiting_plan", f"This run needs your yes first: {approval}.", rid)
        self._spawn(rid, task)
        await self._notify(self.on_start, rid)
        return Started("started", "", rid)

    async def approve(self, run_id: str) -> Started:
        run = self.store.get_run(run_id)
        if run is None:
            return Started("refused", "I do not know that team run.")
        if run["status"] != "awaiting_plan":
            return Started("refused", f"That team run is {run['status']}; there is nothing to approve.", run_id)
        self.store.set_status(run_id, "running", step="starting")
        self._audit("approve", run_id)
        self._spawn(run_id, run["task_text"])
        return Started("started", "", run_id)

    async def cancel(self, run_id: str) -> bool:
        run = self.store.get_run(run_id)
        if run is None or run["status"] in TERMINAL_RUN:
            return False
        if await self.runner.cancel(run_id):
            return True
        self.store.set_status(run_id, "cancelled", step="cancelled")   # waiting for a yes, or not started yet
        for m in self.store.members(run_id):
            if m["status"] in ("queued", "running"):
                self.store.update_member(run_id, m["role_id"], status="cancelled")
        self._audit("cancel", run_id)
        return True

    def _spawn(self, run_id: str, task: str) -> None:
        t = asyncio.create_task(self._go(run_id, task))
        self._bg[run_id] = t
        t.add_done_callback(lambda _t, rid=run_id: self._bg.pop(rid, None))

    async def wait(self, run_id: str) -> None:
        t = self._bg.get(run_id)
        if t is not None:
            await t

    async def _go(self, run_id: str, task: str) -> None:
        try:
            await self.runner.run(run_id, task, parent_tools=self.parent_tools(), parent_ceiling=self.ceiling, skills=self.skill_texts())
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the run row already says why; the chat still gets told
            log.exception("team run crashed")
        await self._after(run_id)

    async def _after(self, run_id: str) -> None:
        run, members = self.store.get_run(run_id), self.store.members(run_id)
        if run is None:
            return
        if run["status"] in ("done", "partial"):
            with contextlib.suppress(Exception):
                learning.record_outcomes(run, members, self.skills_lib, self.agents_lib)
        await self._notify(self.on_finish, run_id)

    # ------------------------------------------------------------------ reading
    def offers(self, run_id: str) -> list[learning.Offer]:
        run = self.store.get_run(run_id)
        if run is None or run["status"] not in ("done", "partial"):
            return []
        out = learning.agent_offers(self.store, run, self.store.members(run_id))
        so = learning.skill_offer(self.store, run)
        return out + ([so] if so else []) + learning.improve_offers(run, self.skills_lib, self.agents_lib)

    def row(self, run_id: str) -> dict[str, Any] | None:
        run = self.store.get_run(run_id)
        if run is None:
            return None
        team = run["team"]
        return {"id": run_id, "session": run["chat_id"], "status": run["status"], "task": run["task_text"], "step": run["step"], "answer": run["result_text"],
                "error": run["error"], "cost_usd": run["cost_usd"], "source": team.source, "shape": team.shape,
                "members": [{"id": m["role_id"], "title": (team.role(m["role_id"]).title if team.role(m["role_id"]) else m["role_id"]), "status": m["status"],
                             "step": m["step"], "origin": m["origin"], "skills": (team.role(m["role_id"]).skills if team.role(m["role_id"]) else [])}
                            for m in self.store.members(run_id)],
                "drafted_skills": [s.name for s in team.ephemeral_skills]}

    async def _notify(self, cb, run_id: str) -> None:
        if cb is None:
            return
        row = self.row(run_id)
        if row is None:
            return
        row["offers"] = [{"kind": o.kind, "text": o.text, "command": o.command} for o in self.offers(run_id)] if row["status"] in ("done", "partial") else []
        try:
            r = cb(row)
            if asyncio.iscoroutine(r):
                await r
        except Exception:  # noqa: BLE001
            log.warning("team callback failed", exc_info=True)
