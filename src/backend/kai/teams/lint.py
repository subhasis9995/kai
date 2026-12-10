"""PTM-21: static lint of a team (SPEC-teams TM-L). Pure code, no model call. An error blocks the run; a warning is shown.

Permissions are *rejected*, never silently trimmed: a role that declares a tool or a ceiling above what the parent turn has is an error,
so the user sees what the planner asked for."""
from __future__ import annotations

from ..approvals import scan_injection
from ..onebrain.catalog import MCP, TOOL, Catalog
from ..skillstudio.lint import LintReport
from ..studio_common import has_secret
from ..tools_registry import Risk
from .spec import CREATION_PREFIXES, ID_RE, SHAPES, Caps, RoleSpec, TeamSpec, risk_named

MAX_PERSONA = 2000
MAX_SKILL_BODY = 1500


def _tool_checks(r: LintReport, where: str, tools: list[str], catalog: Catalog, parent: frozenset[str], ceiling: Risk | None) -> None:
    for t in tools:
        if t.startswith(CREATION_PREFIXES):
            r.add("error", "CREATION_TOOL", f"{where}: `{t}` creates, changes or starts things; a team member may never have it")
            continue
        cap = catalog.get(t)
        if cap is None or cap.kind not in (TOOL, MCP):
            r.add("error", "TOOL_UNKNOWN", f"{where}: tool `{t}` does not exist")
            continue
        if not cap.healthy:
            r.add("error", "TOOL_UNAVAILABLE", f"{where}: tool `{t}` is not available right now ({cap.reason or 'not connected'})")
        if t not in parent:
            r.add("error", "EXCEEDS_PARENT", f"{where}: tool `{t}` is not available to the turn that started this team")
        if ceiling is not None and risk_named(cap.risk, Risk.WRITE_EXTERNAL) > ceiling:
            r.add("error", "ABOVE_CEILING", f"{where}: tool `{t}` is {cap.risk}, above the role's ceiling {ceiling.name}")


def _role(r: LintReport, role: RoleSpec, team: TeamSpec, catalog: Catalog, parent: frozenset[str], parent_ceiling: Risk,
          skill_tools: dict[str, list[str]], ephemeral: dict[str, list[str]]) -> None:
    w = f"role {role.role_id}"
    if not ID_RE.match(role.role_id):
        r.add("error", "ROLE_ID_INVALID", f"{w}: id must be 1-40 characters: lowercase letters, digits, hyphen or underscore")
    if not role.deliverable.strip():
        r.add("error", "DELIVERABLE_MISSING", f"{w}: name what it must hand back")
    if len(role.persona_prompt) > MAX_PERSONA:
        r.add("error", "PERSONA_TOO_LONG", f"{w}: persona is {len(role.persona_prompt)} characters; the limit is {MAX_PERSONA}")
    blob = "\n".join([role.persona_prompt, role.title, role.deliverable])
    if scan_injection(blob):
        r.add("error", "INJECTION", f"{w}: the text contains an instruction-override or shell-pipe pattern")
    if has_secret(blob):
        r.add("error", "SECRET", f"{w}: the text contains something that looks like a key, token or password")
    if risk_named(role.risk_ceiling, Risk.CREDENTIAL) > parent_ceiling:
        r.add("error", "CEILING_EXCEEDS_PARENT", f"{w}: ceiling {role.risk_ceiling} is above what this turn may do ({parent_ceiling.name})")
    _tool_checks(r, w, role.tools, catalog, parent, risk_named(role.risk_ceiling))
    all_skill_tools = {**skill_tools, **ephemeral}
    for s in role.skills:
        if s not in all_skill_tools:
            r.add("error", "SKILL_UNKNOWN", f"{w}: skill `{s}` does not exist")
        else:
            for t in all_skill_tools[s]:
                if t.startswith(CREATION_PREFIXES):
                    r.add("error", "CREATION_TOOL", f"{w}: skill `{s}` uses `{t}`, which a team member may never have")
                elif t not in parent:
                    r.add("error", "EXCEEDS_PARENT", f"{w}: skill `{s}` needs tool `{t}`, which the turn that started this team does not have")
    if not role.effective_tools(parent, all_skill_tools):
        r.add("error", "EMPTY_TOOLS", f"{w}: none of its tools are usable in this turn")


def _shape(r: LintReport, team: TeamSpec) -> None:
    ids = [x.role_id for x in team.roles]
    e = team.edges
    if team.shape not in SHAPES:
        r.add("error", "SHAPE_UNKNOWN", f"unknown shape {team.shape!r}")
    elif team.shape == "fanout_join":
        if len(ids) < 2:
            r.add("error", "FANOUT_TOO_SMALL", "a fan-out needs at least 2 roles (members plus a join)")
        if e.get("join") not in ids:
            r.add("error", "JOIN_MISSING", "a fan-out needs exactly one join role named in edges.join")
    elif team.shape == "pipeline":
        order = list(e.get("order") or [])
        if sorted(order) != sorted(ids) or len(set(order)) != len(order):
            r.add("error", "PIPELINE_ORDER", "edges.order must list every role exactly once")
    elif team.shape == "coordinator":
        if e.get("lead") not in ids or len(ids) < 2:
            r.add("error", "COORDINATOR_EDGES", "a coordinator needs a lead named in edges.lead and at least one other agent")
    elif team.shape == "debate":
        sides = list(e.get("sides") or [])
        if len(sides) < 2 or any(s not in ids for s in sides) or e.get("decider") not in ids or e.get("decider") in sides:
            r.add("error", "DEBATE_EDGES", "a debate needs 2+ sides and a separate decider, all among the roles")
        if int(e.get("rounds") or 1) > team.caps.revisions:
            r.add("error", "DEBATE_ROUNDS", f"rounds may not exceed {team.caps.revisions}")


def lint_team(team: TeamSpec, catalog: Catalog, *, parent_tools: frozenset[str], parent_ceiling: Risk = Risk.WRITE_LOCAL,
              skill_tools: dict[str, list[str]] | None = None, hard: Caps | None = None) -> LintReport:
    """`skill_tools` maps active library skills to their tools. `parent_tools`/`parent_ceiling` are what the starting chat turn has."""
    hard = hard or Caps()
    r, skill_tools = LintReport(), skill_tools or {}
    ids = [x.role_id for x in team.roles]
    if not team.roles:
        r.add("error", "NO_ROLES", "a team needs at least one role")
    if len(team.roles) > min(team.caps.max_agents, hard.max_agents):
        r.add("error", "TOO_MANY_ROLES", f"{len(team.roles)} roles; at most {min(team.caps.max_agents, hard.max_agents)} are allowed")
    if len(set(ids)) != len(ids):
        r.add("error", "ROLE_ID_DUPLICATE", "role ids must be unique")
    if len(team.ephemeral_skills) > hard.max_ephemeral_skills:
        r.add("error", "TOO_MANY_DRAFT_SKILLS", f"at most {hard.max_ephemeral_skills} drafted skills per run")
    ephemeral: dict[str, list[str]] = {}
    for s in team.ephemeral_skills:
        if not ID_RE.match(s.name) or s.name in ephemeral or s.name in skill_tools:
            r.add("error", "DRAFT_SKILL_NAME", f"drafted skill name {s.name!r} is invalid or already used")
        if len(s.body) > MAX_SKILL_BODY:
            r.add("error", "DRAFT_SKILL_LONG", f"drafted skill `{s.name}` is {len(s.body)} characters; the limit is {MAX_SKILL_BODY}")
        if scan_injection(s.body) or scan_injection(s.description):
            r.add("error", "INJECTION", f"drafted skill `{s.name}` contains an instruction-override or shell-pipe pattern")
        if has_secret(s.body):
            r.add("error", "SECRET", f"drafted skill `{s.name}` contains something that looks like a key or token")
        _tool_checks(r, f"drafted skill {s.name}", s.tools, catalog, parent_tools, None)
        ephemeral[s.name] = list(s.tools)
    for role in team.roles:
        _role(r, role, team, catalog, parent_tools, parent_ceiling, skill_tools, ephemeral)
    _shape(r, team)
    cost = sum(x.max_cost_usd for x in team.roles)
    if cost > min(team.caps.max_cost_usd, hard.max_cost_usd):
        r.add("error", "COST_OVER_CAP", f"estimated cost ${cost:.2f} is above the cap ${min(team.caps.max_cost_usd, hard.max_cost_usd):.2f}")
    if team.caps.max_agents > hard.max_agents or team.caps.depth > hard.depth:
        r.add("error", "CAPS_RAISED", "the plan raises a hard cap")
    worst = Risk.READ
    for role in team.roles:
        worst = max(worst, risk_named(role.risk_ceiling))
    r.max_risk = worst.name
    return r


def needs_approval(team: TeamSpec, estimate_usd: float, *, hard: Caps | None = None) -> str:
    """'' when the plan may start by itself, else why you must say yes first (TM-C2)."""
    hard = hard or Caps()
    if len(team.roles) > min(team.caps.auto_approve_agents, hard.auto_approve_agents):
        return f"{len(team.roles)} agents is more than {min(team.caps.auto_approve_agents, hard.auto_approve_agents)}"
    if estimate_usd > min(team.caps.auto_approve_usd, hard.auto_approve_usd):
        return f"estimated cost ${estimate_usd:.2f} is above ${min(team.caps.auto_approve_usd, hard.auto_approve_usd):.2f}"
    if any(risk_named(r.risk_ceiling) > Risk.WRITE_LOCAL for r in team.roles):
        return "a role can act outside this computer"
    if any(r.origin == "drafted" and risk_named(r.risk_ceiling) > Risk.READ for r in team.roles):
        return "a drafted agent can write"
    return ""
