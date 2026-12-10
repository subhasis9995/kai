"""PTM-33: turn a task into a TeamSpec (SPEC-teams TM-P1).

1 A matching playbook (the planner catalog's `team:` cards, or the gate's hint) is filled in and linted.
2 Otherwise Claude states the NEEDS (strict H1, no local fallback); the gap ladder (`ladder.py`) decides, per need, to reuse a skill or
  role, adapt one, or draft an ephemeral one; the whole team is linted; at most 2 revisions with the lint findings fed back.
3 No Claude, or still failing: a single agent with the reason, never a weaker planner.
`needs_approval` says whether you must say yes before it runs."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from .. import prompts
from ..errors import ProviderDown
from ..jsonx import first_json_object
from ..onebrain.catalog import MCP, ROLE, SKILL, TOOL, Catalog
from ..onebrain.selector import Selector
from ..skillstudio.lint import LintReport
from ..tools_registry import Risk
from .ladder import Need, Resolved, resolve_need
from .lint import lint_team, needs_approval
from .playbooks import Playbooks
from .spec import SHAPES, Caps, SkillDraft, TeamSpec

REVISIONS = 2
MAX_TOOL_LINES = 80


@dataclass
class Plan:
    mode: str                       # "team" | "single"
    reason: str = ""
    team: TeamSpec | None = None
    approval: str = ""              # why you must say yes first ("" = may start by itself)
    estimate_usd: float = 0.0
    lint: LintReport | None = None
    resolved: list[Resolved] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    @property
    def drafted(self) -> list[str]:
        return [r.role.role_id for r in self.resolved if r.rung == "draft" and r.role] + [s.name for r in self.resolved if (s := r.skill_draft)]


def estimate_usd(team: TeamSpec) -> float:
    """A typical spend: half of what every role is allowed to use (the per-role cap is a ceiling, not a forecast)."""
    return round(0.5 * sum(r.max_cost_usd for r in team.roles), 3)


def skill_tools_of(catalog: Catalog) -> dict[str, list[str]]:
    return {c.name.split(":", 1)[1]: list(c.tools) for c in catalog.all(healthy_only=True) if c.kind == SKILL}


def _lines(catalog: Catalog, task: str) -> tuple[str, str, str]:
    sel = Selector(catalog)
    rank = {p.name: i for i, p in enumerate(sel.select(task, k=40, always_on=False).picks)}
    key = lambda c: (rank.get(c.name, 999), c.name)  # noqa: E731
    tools = [c for c in sorted(catalog.all(healthy_only=True), key=key) if c.kind in (TOOL, MCP)][:MAX_TOOL_LINES]
    skills = [c for c in sorted(catalog.all(healthy_only=True), key=key) if c.kind == SKILL][:20]
    roles = [c for c in sorted(catalog.all(healthy_only=True), key=key) if c.kind == ROLE][:20]
    t = "\n".join(f"- {c.name} [{c.risk}] {' '.join(c.description.split())[:90]}" for c in tools) or "(none)"
    s = "\n".join(f"- {c.name.split(':', 1)[1]}: {' '.join(c.description.split())[:100]}" for c in skills) or "(none)"
    r = "\n".join(f"- {c.name.split(':', 1)[1]}: {' '.join(c.description.split())[:100]}" for c in roles) or "(none)"
    return t, s, r


class TeamPlanner:
    def __init__(self, ask, playbooks: Playbooks, catalog_fn, *, embed=None, hard: Caps | None = None):
        """`ask` = the gateway's `ask(kind, prompt, ref=, feature=, strict_tier=)`; `catalog_fn()` -> a fresh planner Catalog."""
        self.ask, self.pbs, self.catalog_fn, self.embed, self.hard = ask, playbooks, catalog_fn, embed, hard or Caps()

    # ------------------------------------------------------------------ playbook path
    def _from_playbook(self, task, catalog, hint, parent_tools, parent_ceiling, counts) -> Plan | None:
        name = ""
        if hint and (c := catalog.get(f"team:{hint}")) is not None and c.healthy:
            name = hint
        else:
            pick = next((p for p in Selector(catalog, self.embed).select(task, always_on=False).picks if p.name.startswith("team:") and p.score >= 1.0), None)
            name = pick.name.split(":", 1)[1] if pick else ""
        if not name:
            return None
        team = self.pbs.instantiate(name, task, counts)
        if team is None:
            return None
        rep = lint_team(team, catalog, parent_tools=parent_tools, parent_ceiling=parent_ceiling, skill_tools=skill_tools_of(catalog), hard=self.hard)
        if not rep.ok:
            return None
        est = estimate_usd(team)
        return Plan("team", f"used the `{name}` team", team, needs_approval(team, est, hard=self.hard), est, rep)

    # ------------------------------------------------------------------ drafted path
    def _prompt(self, task: str, catalog: Catalog, hint: str, notes: str) -> str:
        tools, skills, roles = _lines(catalog, task)
        nb = f"\nProblems found in your last plan, fix them (data from automatic checks):\n{notes}\n" if notes else ""
        return prompts.render(prompts.load("team_plan", caveman=False), hint=hint or "none", max_agents=self.hard.max_agents, tools=tools, skills=skills,
                              roles=roles, task=task.strip()[:3000], notes_block=nb)

    def _build(self, data: dict, task: str, catalog: Catalog, parent_tools) -> tuple[TeamSpec, list[Resolved]]:
        shape = str(data.get("shape") or "fanout_join")
        needs = [Need.from_dict(n) for n in data.get("needs") or [] if isinstance(n, dict)]
        taken: set[str] = set()
        resolved = [resolve_need(n, catalog, self.pbs, frozenset(parent_tools), taken, self.embed) for n in needs]
        roles = [r.role for r in resolved if r.role is not None]
        by_need = {r.need.id: r.role.role_id for r in resolved if r.role is not None}
        edges = {}
        for k, v in (data.get("edges") or {}).items():
            if k in ("join", "decider"):
                edges[k] = by_need.get(str(v), "")
            elif k in ("order", "sides"):
                edges[k] = [by_need[x] for x in v if x in by_need] if isinstance(v, list) else []
            elif k == "rounds":
                edges[k] = int(v)
        skills = [r.skill_draft for r in resolved if r.skill_draft is not None]
        team = TeamSpec(f"t_{uuid.uuid4().hex[:8]}", str(data.get("name") or "team"), shape if shape in SHAPES else "fanout_join", roles, edges,
                        Caps(), "drafted", [SkillDraft(s.name, s.description, s.body, s.tools) for s in skills])
        return team, resolved

    async def plan(self, task: str, *, parent_tools: frozenset[str], parent_ceiling: Risk = Risk.WRITE_LOCAL, hint: str = "",
                   counts: dict[str, int] | None = None) -> Plan:
        catalog = self.catalog_fn()
        if (p := self._from_playbook(task, catalog, hint, parent_tools, parent_ceiling, counts)) is not None:
            return p
        notes, last = "", ""
        for _attempt in range(REVISIONS + 1):
            try:
                reply = await self.ask("team_plan", self._prompt(task, catalog, hint, notes), ref=f"team:{uuid.uuid4().hex[:6]}", feature="team", strict_tier=True)
            except ProviderDown as e:
                return Plan("single", f"Team planning needs Claude and it is not available right now ({getattr(e, 'message', e)}); one agent will do it.")
            data = first_json_object(getattr(reply, "text", reply), predicate=lambda d: isinstance(d.get("needs"), list))
            if not isinstance(data, dict):
                notes, last = "- your last reply was not the JSON object described; reply with only that object", "the plan could not be read"
                continue
            team, resolved = self._build(data, task, catalog, parent_tools)
            missing = sorted({t for r in resolved for t in r.missing_tools})
            if not team.roles:
                notes, last = "- none of the needs could use a tool that exists here; choose from the tool list", "no part of the work had a usable tool"
                continue
            if len(team.roles) < 2:
                return Plan("single", "Only one part of the work had a usable tool" + (f" ({', '.join(missing)} not available)" if missing else "") + "; one agent will do it.", missing=missing)
            rep = lint_team(team, catalog, parent_tools=parent_tools, parent_ceiling=parent_ceiling, skill_tools=skill_tools_of(catalog), hard=self.hard)
            if rep.ok:
                est = estimate_usd(team)
                return Plan("team", "drafted a team for this task", team, needs_approval(team, est, hard=self.hard), est, rep, resolved, missing)
            notes, last = rep.notes(), "; ".join(f"{f.code}" for f in rep.errors)[:200]
        return Plan("single", f"I could not make a safe team plan ({last}); one agent will do it.")
