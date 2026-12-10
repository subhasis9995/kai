"""PTM-40: the gap ladder (SPEC-teams TM-I3). For each need the planner states, in this order:

  1 skill    an existing skill covers the procedure            -> attach it to the role
  2 role     an existing saved role already does the job       -> use it (origin `library`)
  3 adapt    that role lacks a tool or a skill                 -> an ephemeral variant with the extras (origin `adapted`)
  4 draft    nothing fits                                      -> an ephemeral role (origin `drafted`); an ephemeral skill ONLY if the
                                                                  need has a repeatable multi-step procedure and no skill covers it
  5 missing  a wanted tool does not exist / is unavailable     -> reported, never invented; a role left with no tool is dropped

Deterministic given the catalog: the model states needs, code decides reuse vs draft."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from ..onebrain.catalog import MCP, ROLE, SKILL, TOOL, Catalog
from ..onebrain.selector import Selector
from .playbooks import Playbooks
from .spec import RoleSpec, SkillDraft, risk_named

SKILL_MIN = 1.0
ROLE_MIN = 1.0


@dataclass
class Need:
    id: str
    title: str = ""
    description: str = ""
    persona: str = ""
    tools: list[str] = field(default_factory=list)
    skill: str = ""
    procedure: list[str] = field(default_factory=list)
    deliverable: str = ""
    risk_ceiling: str = "READ"
    tier: str = "H1"

    @classmethod
    def from_dict(cls, d: dict) -> Need:
        proc = d.get("procedure")
        return cls(str(d.get("id") or ""), str(d.get("title") or ""), str(d.get("description") or ""), str(d.get("persona") or ""),
                   [str(t) for t in d.get("tools") or []], str(d.get("skill") or ""),
                   [str(x) for x in proc] if isinstance(proc, list) else [], str(d.get("deliverable") or ""),
                   str(d.get("risk_ceiling") or "READ"), str(d.get("tier") or "H1"))


@dataclass
class Resolved:
    need: Need
    rung: str                                   # skill | role | adapt | draft | missing
    role: RoleSpec | None = None
    skill_draft: SkillDraft | None = None
    missing_tools: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def slug(text: str, fallback: str = "agent") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:30]
    return s or fallback


def _uniq(base: str, taken: set[str]) -> str:
    rid, n = base, 2
    while rid in taken:
        rid, n = f"{base}-{n}", n + 1
    taken.add(rid)
    return rid


DEFAULT_THINKER_TOOL = "recall_memory"


def resolve_need(need: Need, catalog: Catalog, pbs: Playbooks, parent_tools: frozenset[str], taken: set[str], embed=None) -> Resolved:
    sel = Selector(catalog, embed)
    query = f"{need.title}. {need.description}".strip(". ")
    notes: list[str] = []
    # tools: keep what exists, is healthy and the turn has; the rest is reported (rung 5), never invented
    tools, missing = [], []
    for t in need.tools:
        c = catalog.get(t)
        if c is not None and c.kind in (TOOL, MCP) and c.healthy and t in parent_tools:
            tools.append(t)
        elif c is None or c.kind not in (TOOL, MCP) or not c.healthy or t not in parent_tools:
            missing.append(t)
    # rung 1: a skill that covers it
    skill_name = ""
    if need.skill and (c := catalog.get(f"skill:{need.skill}")) is not None and c.kind == SKILL and c.healthy:
        skill_name = need.skill
    else:
        picks = sel.select(query, always_on=False).picks
        best = next((p for p in picks if p.name.startswith("skill:") and p.score >= SKILL_MIN), None)
        if best is not None:
            skill_name = best.name.split(":", 1)[1]
    if skill_name:
        notes.append(f"uses your skill `{skill_name}`")
        for t in catalog.get(f"skill:{skill_name}").tools:   # the skill's tools come with it (still limited to the turn by to_scope)
            if t not in tools and t in parent_tools:
                tools.append(t)
    # rung 2/3: a saved role that already does the job
    pick = next((p for p in sel.select(query, always_on=False).picks if p.name.startswith("role:") and p.score >= ROLE_MIN), None)
    base = pbs.role(pick.name.split(":", 1)[1]) if pick is not None else None
    if base is not None:
        extra_tools = [t for t in tools if t not in base.tools]
        extra_skills = [skill_name] if skill_name and skill_name not in base.skills else []
        if not extra_tools and not extra_skills:
            role = RoleSpec.from_dict({**base.to_dict(), "role_id": _uniq(base.role_id, taken), "base_id": base.role_id})
            return Resolved(need, "role", role, None, missing, [*notes, f"reuses your agent `{base.role_id}`"])
        role = RoleSpec.from_dict({**base.to_dict(), "role_id": _uniq(f"{base.role_id}-plus", taken), "origin": "adapted", "base_id": base.role_id,
                                   "tools": [*base.tools, *extra_tools], "skills": [*base.skills, *extra_skills]})
        return Resolved(need, "adapt", role, None, missing, [*notes, f"adapts your agent `{base.role_id}` for this task"])
    # rung 4: draft. A thinking role (a brainstormer, a judge) asks for no tools: it gets the harmless read-only memory lookup so it is never tool-less (EMPTY_TOOLS)
    if not tools and not skill_name and not need.tools and DEFAULT_THINKER_TOOL in parent_tools:
        tools = [DEFAULT_THINKER_TOOL]
        need = replace(need, tier="H1")   # ideas and judgement are reasoning work (ADR-008 D1); found live: a small local model loops on the lookup instead of answering
    if not tools and not skill_name:
        return Resolved(need, "missing", None, None, missing, [*notes, "no usable tool for this part"])
    draft = None
    if need.procedure and not skill_name:
        sname = _uniq(slug(need.id or need.title, "procedure"), set())
        draft = SkillDraft(sname, need.description or need.title, "\n".join(f"{i}. {s}" for i, s in enumerate(need.procedure, 1))[:1500], list(tools))
        notes.append(f"drafted a skill `{sname}` for this run")
    role = RoleSpec.from_dict({
        "role_id": _uniq(slug(need.id or need.title), taken), "title": need.title or need.id, "persona_prompt": need.persona, "tools": tools,
        "skills": [x for x in (skill_name, draft.name if draft else "") if x], "risk_ceiling": risk_named(need.risk_ceiling).name,
        "tier": need.tier, "deliverable": need.deliverable or "your findings", "origin": "drafted", "description": need.description,
        "max_cost_usd": 0.3})
    return Resolved(need, "draft", role, draft, missing, [*notes, "drafted a new agent for this run"])


def role_kinds(catalog: Catalog) -> list[str]:
    return [c.name for c in catalog.all() if c.kind == ROLE]
