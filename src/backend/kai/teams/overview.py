"""PTM-80: the map behind the Agents page. Every team playbook drawn as columns of roles (what runs first, what runs together, what joins),
plus the role each `/build` phase acts as. Read-only and cheap: files in, plain data out; nothing here calls a model."""
from __future__ import annotations

from ..build.personas import ROLE_OF_PHASE
from .playbooks import Playbook, Playbooks

Info = dict[str, dict]   # role id -> {"title", "status"}


def role_info(pb: Playbooks) -> Info:
    """Title and status of every saved agent, read once per call (a role file that cannot be read still appears, by name)."""
    titles = {r.role_id: r.title for r in pb.library_roles(active_only=False)}
    return {s["name"]: {"title": titles.get(s["name"]) or s["name"], "status": s.get("status", "")} for s in pb.agents.all_skills()}


def _cell(info: Info, rid: str, lo: int = 1, hi: int = 1) -> dict:
    row = info.get(rid)
    return {"role_id": rid, "min": lo, "max": hi, "title": row["title"] if row else rid, "exists": row is not None, "status": row["status"] if row else "missing"}


def columns(play: Playbook, info: Info) -> list[list[dict]]:
    """What runs together is one column; columns run left to right (SPEC-teams TM-D4 shapes)."""
    refs = {rid: (lo, hi) for rid, lo, hi in play.role_refs}
    cell = lambda rid: _cell(info, rid, *refs.get(rid, (1, 1)))   # noqa: E731
    e = play.edges
    if play.shape == "pipeline":
        order = [r for r in (e.get("order") or [rid for rid, *_ in play.role_refs]) if r in refs]
        return [[cell(r)] for r in order]
    if play.shape == "debate":
        sides, decider = [r for r in e.get("sides") or [] if r in refs], e.get("decider")
        return [c for c in ([cell(r) for r in sides], [cell(decider)] if decider in refs else []) if c]
    join = e.get("join")
    branches = [rid for rid, *_ in play.role_refs if rid != join]
    return [c for c in ([cell(r) for r in branches], [cell(join)] if join in refs else []) if c]


def pipelines(pb: Playbooks) -> dict:
    info = role_info(pb)
    teams = [{"name": p.name, "description": p.description, "when_to_use": p.when_to_use, "examples": p.examples, "shape": p.shape, "caps": p.caps,
              "rounds": p.edges.get("rounds"), "note": p.body, "columns": columns(p, info)} for p in pb.all()]
    build = [{"phase": phase, "role_id": rid, "exists": rid in info} for phase, rid in ROLE_OF_PHASE.items()]
    return {"teams": teams, "build": build}
