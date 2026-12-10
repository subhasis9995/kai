"""PTM-30: the planner catalog. Same `Capability` / `Catalog` / `Selector` as chat, plus a card per saved role (`role:<id>`) and per team
playbook (`team:<name>`). It is a SEPARATE Catalog instance: the chat selector never sees these cards, so chat routing and its golden
tests cannot move. `Catalog.with_candidate` works on it for a role under test."""
from __future__ import annotations

from ..onebrain.catalog import ROLE, TEAM, Capability, Catalog
from ..tools_registry import Risk
from .playbooks import Playbook, Playbooks
from .spec import RoleSpec, risk_named


def role_card(r: RoleSpec, base: Catalog | None = None, *, examples: tuple = (), negative: tuple = ()) -> Capability:
    healthy, why = True, ""
    if base is not None:
        for t in r.tools:
            c = base.get(t)
            if c is None or not c.healthy:
                healthy, why = False, f"tool {t} is not available"
                break
    ceil = risk_named(r.risk_ceiling)
    return Capability(name=f"role:{r.role_id}", kind=ROLE, description=r.description or r.title, when_to_use=r.deliverable,
                      examples=tuple(examples), negative_phrases=tuple(negative), risk=Risk(ceil).name, tools=tuple(r.tools),
                      body=r.persona_prompt[:1500], healthy=healthy, reason=why)


def team_card(pb: Playbook, healthy: bool = True, reason: str = "") -> Capability:
    return Capability(name=f"team:{pb.name}", kind=TEAM, description=pb.description, when_to_use=pb.when_to_use, examples=tuple(pb.examples),
                      body=pb.body[:1500], healthy=healthy, reason=reason)


def planner_catalog(base: Catalog, pbs: Playbooks) -> Catalog:
    """`base` (tools, MCP, skills) plus role and team cards. `base` itself is not modified."""
    caps = list(base.all())
    roles = {r.role_id: r for r in pbs.library_roles()}
    for r in roles.values():
        examples, negative = (), ()
        try:   # examples / negative phrases live in the front matter
            from ..onebrain.catalog import _front  # noqa: PLC0415
            fm, _ = _front(pbs.agents.read_skill(r.role_id))
            examples = tuple(x.strip() for x in fm.get("examples", "").split("|") if x.strip())
            negative = tuple(x.strip() for x in fm.get("negative_phrases", "").split(",") if x.strip())
        except Exception:  # noqa: BLE001, S110
            pass
        caps.append(role_card(r, base, examples=examples, negative=negative))
    for pb in pbs.all():
        missing = [rid for rid, _lo, _hi in pb.role_refs if rid not in roles]
        caps.append(team_card(pb, not missing, f"missing role {missing[0]}" if missing else ""))
    return Catalog(caps)
