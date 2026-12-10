"""PTM-31: roles and team playbooks as files (SPEC-teams TM-D3, TM-D4).

AGENT.md  front matter: title, description, tools, skills, tier, risk_ceiling, deliverable, examples (a | b), negative_phrases, max_steps;
          the body is the persona.
TEAM.md   front matter: description, when_to_use, examples, shape, roles (comma list; `id*3` repeats a role, `id*3-5` lets the planner
          choose 3 to 5), join / order / sides / decider / rounds, caps (`max_agents=5, parallel=3`); the body says how the join works.
Placeholders `{task}` in persona/deliverable are filled with plain text replacement (never format strings)."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..onebrain.catalog import _front
from ..paths import agents_dir, teams_dir
from .agents import AgentLibrary
from .spec import Caps, RoleSpec, TeamSpec

MAX_TASK_IN_PERSONA = 400


def _list(v: str, sep: str = ",") -> list[str]:
    return [x.strip() for x in (v or "").split(sep) if x.strip()]


def role_from_text(role_id: str, text: str, *, origin: str = "library") -> RoleSpec:
    fm, body = _front(text)
    return RoleSpec.from_dict({
        "role_id": role_id, "title": fm.get("title") or role_id, "persona_prompt": body.strip(), "tools": _list(fm.get("tools", "")),
        "skills": _list(fm.get("skills", "")), "risk_ceiling": fm.get("risk_ceiling") or "READ", "tier": fm.get("tier") or "H1",
        "deliverable": fm.get("deliverable", ""), "max_steps": int(fm.get("max_steps") or 12), "origin": origin,
        "description": fm.get("description", ""), "max_cost_usd": float(fm.get("max_cost_usd") or 0.3),
        "pattern": (fm.get("pattern") or "single").strip().lower(), "members": _list(fm.get("members", "")), "rounds": int(fm.get("rounds") or 1)})


def role_to_text(r: RoleSpec, examples: list[str] | None = None, negative: list[str] | None = None) -> str:
    fm = [f"title: {r.title}", f"description: {r.description or r.title}", f"tools: {', '.join(r.tools)}", f"skills: {', '.join(r.skills)}",
          f"tier: {r.tier}", f"risk_ceiling: {r.risk_ceiling}", f"deliverable: {r.deliverable}", f"max_steps: {r.max_steps}",
          f"max_cost_usd: {r.max_cost_usd}"]
    if r.pattern != "single" or r.members:
        fm += [f"pattern: {r.pattern}", f"members: {', '.join(r.members)}"] + ([f"rounds: {r.rounds}"] if r.rounds > 1 else [])
    if examples:
        fm.append("examples: " + " | ".join(examples))
    if negative:
        fm.append("negative_phrases: " + ", ".join(negative))
    return "---\n" + "\n".join(fm) + "\n---\n" + r.persona_prompt.strip() + "\n"


@dataclass
class Playbook:
    name: str
    description: str = ""
    when_to_use: str = ""
    examples: list[str] = field(default_factory=list)
    shape: str = "fanout_join"
    role_refs: list[tuple[str, int, int]] = field(default_factory=list)   # (role_id, min, max)
    edges: dict = field(default_factory=dict)
    caps: dict = field(default_factory=dict)
    body: str = ""


def parse_playbook(name: str, text: str) -> Playbook:
    fm, body = _front(text)
    refs = []
    for part in _list(fm.get("roles", "")):
        m = re.fullmatch(r"([a-z0-9_-]+)(?:\*(\d+)(?:-(\d+))?)?", part)
        if not m:
            continue
        lo = int(m.group(2) or 1)
        refs.append((m.group(1), lo, int(m.group(3) or lo)))
    edges: dict = {}
    for k in ("join", "decider"):
        if fm.get(k):
            edges[k] = fm[k]
    for k in ("order", "sides"):
        if fm.get(k):
            edges[k] = _list(fm[k])
    if fm.get("rounds"):
        edges["rounds"] = int(fm["rounds"])
    caps = {}
    for kv in _list(fm.get("caps", "")):
        if "=" in kv:
            k, v = kv.split("=", 1)
            if k.strip() in Caps.__dataclass_fields__:
                caps[k.strip()] = float(v) if "." in v else int(v)
    return Playbook(name, fm.get("description", ""), fm.get("when_to_use", ""), _list(fm.get("examples", ""), "|"), fm.get("shape") or "fanout_join",
                    refs, edges, caps, body.strip())


class Playbooks:
    """Reads TEAM.md playbooks and the roles they name from the saved-agent library."""

    def __init__(self, home, agents: AgentLibrary | None = None):
        self.home = Path(home)
        self.dir = teams_dir(self.home)
        self.agents = agents or AgentLibrary(self.home)

    def names(self) -> list[str]:
        return sorted(p.parent.name for p in self.dir.glob("*/TEAM.md")) if self.dir.exists() else []

    def get(self, name: str) -> Playbook | None:
        p = self.dir / name / "TEAM.md"
        return parse_playbook(name, p.read_text(encoding="utf-8")) if p.exists() and re.fullmatch(r"[A-Za-z0-9_-]+", name) else None

    def all(self) -> list[Playbook]:
        return [pb for n in self.names() if (pb := self.get(n))]

    def library_roles(self, *, active_only: bool = True) -> list[RoleSpec]:
        out = []
        for s in self.agents.all_skills():
            if active_only and s.get("status") != "active":
                continue
            try:
                out.append(role_from_text(s["name"], self.agents.read_skill(s["name"])))
            except Exception:  # noqa: BLE001 - one unreadable role file must not hide the rest
                continue
        return out

    def role(self, role_id: str) -> RoleSpec | None:
        return next((r for r in self.library_roles() if r.role_id == role_id), None)

    def instantiate(self, name: str, task: str, counts: dict[str, int] | None = None) -> TeamSpec | None:
        """A TeamSpec from a playbook. `counts` picks how many of a repeated role (clamped to its range). Missing library roles -> None."""
        pb = self.get(name)
        if pb is None:
            return None
        counts = counts or {}
        roles: list[RoleSpec] = []
        for rid, lo, hi in pb.role_refs:
            base = self.role(rid)
            if base is None:
                return None
            n = max(lo, min(hi, int(counts.get(rid, lo))))
            for i in range(1, n + 1):
                r = RoleSpec.from_dict({**base.to_dict(), "role_id": rid if n == 1 and hi == 1 else f"{rid}-{i}", "base_id": rid})
                r.persona_prompt = r.persona_prompt.replace("{task}", task[:MAX_TASK_IN_PERSONA])
                r.deliverable = r.deliverable.replace("{task}", task[:MAX_TASK_IN_PERSONA])
                roles.append(r)
        edges = dict(pb.edges)
        for k in ("join", "decider"):
            if k in edges and not any(r.role_id == edges[k] for r in roles):
                return None
        for k in ("order", "sides"):
            if k in edges:   # a repeated role in an order/side list expands to all its copies
                expanded = []
                for rid in edges[k]:
                    expanded += [r.role_id for r in roles if r.role_id == rid or re.fullmatch(re.escape(rid) + r"-\d+", r.role_id)]
                edges[k] = expanded
        caps = Caps(**{**{"max_agents": 8}, **pb.caps})
        return TeamSpec(f"t_{uuid.uuid4().hex[:8]}", pb.name, pb.shape, roles, edges, Caps().clamp(caps), f"playbook:{name}")


__all__ = ["Playbook", "Playbooks", "agents_dir", "parse_playbook", "role_from_text", "role_to_text"]
