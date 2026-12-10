"""PTM-20: the data a team is made of (SPEC-teams TM-D1, TM-D2, TM-I2).

A `RoleSpec` is a specialist (persona, tools, attached skills, tier, ceiling); a `TeamSpec` is roles plus a shape and caps. Both are plain
data (JSON round-trip), so a playbook file, a drafted team and a saved run all look the same. Permissions never widen: a member's tools
are `(role.tools + attached skills' tools)` intersected with the parent turn's tools, and its ceiling is the lower of role and parent. The
scope it yields is always `strict`, so an empty tool set can never turn into "every tool" (PTM-12)."""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from ..agent_scope import AgentScope
from ..tools_registry import Risk

SHAPES = ("pipeline", "fanout_join", "debate", "coordinator")
PATTERNS = ("single", "sequential", "parallel", "critique", "debate", "coordinator")   # how ONE agent works with the agents it calls
TIERS = ("L", "H1", "H2")
ORIGINS = ("library", "adapted", "drafted")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
CREATION_PREFIXES = ("skill_", "agent_", "team_")   # a member may never create, change or start anything (TM-I7)


class SpecError(ValueError):
    pass


class EmptyToolsError(SpecError):
    """A member whose effective tool set is empty: refused instead of becoming allow-all."""


def risk_named(name: str, default: Risk = Risk.READ) -> Risk:
    try:
        return Risk[str(name).upper()]
    except KeyError:
        return default   # an unknown risk name falls back to the safer side


@dataclass(frozen=True)
class Caps:
    """Hard limits; the planner can lower them but never raise them above these defaults (TM-C)."""
    max_agents: int = 8
    depth: int = 2
    revisions: int = 3
    parallel: int = 3
    max_ephemeral_skills: int = 3
    max_cost_usd: float = 3.0
    auto_approve_agents: int = 4
    auto_approve_usd: float = 1.0
    max_steps: int = 12

    def clamp(self, other: Caps) -> Caps:
        """`other` (from a playbook or a draft) can only be tighter than self."""
        return Caps(**{k: (min(v, getattr(self, k)) if k != "auto_approve_agents" else min(v, self.auto_approve_agents))
                       for k, v in asdict(other).items()})


@dataclass
class SkillDraft:
    """An ephemeral skill: lives inside one run, never in the library (TM-A3)."""
    name: str
    description: str = ""
    body: str = ""
    tools: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> SkillDraft:
        return cls(str(d.get("name", "")), str(d.get("description", "")), str(d.get("body", "")), [str(t) for t in d.get("tools") or []])


@dataclass
class RoleSpec:
    role_id: str
    title: str = ""
    persona_prompt: str = ""
    tools: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    risk_ceiling: str = "READ"
    tier: str = "H1"
    deliverable: str = ""
    max_steps: int = 12
    max_cost_usd: float = 0.5
    origin: str = "library"
    description: str = ""
    base_id: str = ""        # the saved role this one came from (for `record_use`); "" for a drafted role
    pattern: str = "single"  # how this agent works with `members` (other saved agents it calls); see PATTERNS and orchestrate.py
    members: list[str] = field(default_factory=list)
    rounds: int = 1          # debate / critique: how many rounds at most (capped by the team's `revisions`)

    @property
    def signature(self) -> str:
        """Normalized hash of what the role is (title, tools, skills), to spot the same drafted role in two runs (TM-I5)."""
        key = "|".join([re.sub(r"\W+", " ", self.title.lower()).strip(), ",".join(sorted(self.tools)), ",".join(sorted(self.skills))])
        return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "signature": self.signature}

    @classmethod
    def from_dict(cls, d: dict) -> RoleSpec:
        if not isinstance(d, dict) or not d.get("role_id"):
            raise SpecError("a role needs a role_id")
        tier = str(d.get("tier") or "H1")
        origin = str(d.get("origin") or "library")
        return cls(role_id=str(d["role_id"]), title=str(d.get("title") or d["role_id"]), persona_prompt=str(d.get("persona_prompt") or ""),
                   tools=[str(t) for t in d.get("tools") or []], skills=[str(s) for s in d.get("skills") or []],
                   risk_ceiling=risk_named(d.get("risk_ceiling") or "READ").name, tier=tier if tier in TIERS else "H1",
                   deliverable=str(d.get("deliverable") or ""), max_steps=int(d.get("max_steps") or 12),
                   max_cost_usd=float(d.get("max_cost_usd") or 0.5), origin=origin if origin in ORIGINS else "library",
                   description=str(d.get("description") or ""), base_id=str(d.get("base_id") or ""),
                   pattern=str(d.get("pattern") or "single") if str(d.get("pattern") or "single") in PATTERNS else "single",
                   members=[str(m) for m in d.get("members") or []], rounds=max(1, int(d.get("rounds") or 1)))

    # ---- TM-I2: permissions never widen
    def effective_tools(self, parent_tools: frozenset[str], skill_tools: dict[str, list[str]] | None = None) -> frozenset[str]:
        declared = set(self.tools)
        for s in self.skills:
            declared |= set((skill_tools or {}).get(s, ()))
        return frozenset(t for t in declared if not t.startswith(CREATION_PREFIXES)) & frozenset(parent_tools)   # defence in depth: lint rejects them first (TM-I7)

    def effective_ceiling(self, parent_ceiling: Risk) -> Risk:
        return min(risk_named(self.risk_ceiling), parent_ceiling)

    def to_scope(self, parent_tools: frozenset[str], parent_ceiling: Risk, skill_tools: dict[str, list[str]] | None = None) -> AgentScope:
        tools = self.effective_tools(parent_tools, skill_tools)
        if not tools:
            raise EmptyToolsError(f"role {self.role_id} has no usable tools (none of its tools are available in this turn)")
        return AgentScope(self.role_id, self.persona_prompt, tools, self.effective_ceiling(parent_ceiling), strict=True)


@dataclass
class TeamSpec:
    team_id: str
    name: str = ""
    shape: str = "fanout_join"
    roles: list[RoleSpec] = field(default_factory=list)
    edges: dict[str, Any] = field(default_factory=dict)   # fanout_join: {"join": role_id}; pipeline: {"order": [...]}; debate: {"sides": [...], "decider": id, "rounds": n}
    caps: Caps = field(default_factory=Caps)
    source: str = "drafted"                                # "playbook:<name>" | "drafted"
    ephemeral_skills: list[SkillDraft] = field(default_factory=list)

    def role(self, role_id: str) -> RoleSpec | None:
        return next((r for r in self.roles if r.role_id == role_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {"team_id": self.team_id, "name": self.name, "shape": self.shape, "roles": [r.to_dict() for r in self.roles],
                "edges": self.edges, "caps": asdict(self.caps), "source": self.source,
                "ephemeral_skills": [asdict(s) for s in self.ephemeral_skills]}

    @classmethod
    def from_dict(cls, d: dict) -> TeamSpec:
        if not isinstance(d, dict) or not d.get("team_id"):
            raise SpecError("a team needs a team_id")
        shape = str(d.get("shape") or "fanout_join")
        if shape not in SHAPES:
            raise SpecError(f"unknown shape: {shape}")
        caps_in = {k: v for k, v in (d.get("caps") or {}).items() if k in Caps.__dataclass_fields__}
        return cls(team_id=str(d["team_id"]), name=str(d.get("name") or d["team_id"]), shape=shape,
                   roles=[RoleSpec.from_dict(r) for r in d.get("roles") or []], edges=dict(d.get("edges") or {}),
                   caps=Caps(**caps_in), source=str(d.get("source") or "drafted"),
                   ephemeral_skills=[SkillDraft.from_dict(s) for s in d.get("ephemeral_skills") or []])
