"""Agent orchestration: ONE saved agent that calls other saved agents (the agent is the lead, `members` are the agents it calls).

The runtime is the team engine that already exists; a pattern is only a way to lay the lead and its members out as a `TeamSpec`:

sequential   members run one after another, each reading the one before; the lead goes last and writes the final answer.
parallel     members run together on the same task; the lead joins their work into one answer.
critique     the lead drafts, the first member reviews it; "VERDICT: needs_revision" sends the draft back (at most `rounds` times).
             More members review in a chain, each one the reviewer of the one before.
debate       members argue opposing sides for `rounds` rounds; the lead rules.
coordinator  the lead reads the task, picks which members to call (and what to ask each), calls them together, then combines the answers.

Depth is one: a member that has members of its own is called as a plain agent. Permissions never widen (the team lint and `RoleSpec.to_scope`
apply to every member exactly as in any team)."""
from __future__ import annotations

import uuid
from typing import Any

from .spec import PATTERNS, Caps, RoleSpec, TeamSpec

MAX_TASK_IN_PERSONA = 400
MIN_MEMBERS = {"single": 0, "sequential": 1, "parallel": 1, "critique": 1, "debate": 2, "coordinator": 1}

INFO: dict[str, dict[str, Any]] = {
    "single": {"label": "Works alone", "hint": "One agent, its own skills and tools. No other agent is called.", "lead": "does the work", "member": "", "min": 0},
    "sequential": {"label": "Sequential", "hint": "Members run one after another; each reads the previous output. This agent writes the final answer.",
                   "lead": "finishes the chain", "member": "stage", "min": 1},
    "parallel": {"label": "Parallel", "hint": "Members work on the task at the same time. This agent joins their results into one answer.",
                 "lead": "joins the results", "member": "worker", "min": 1},
    "critique": {"label": "Critique loop", "hint": "This agent drafts; the first member reviews it and can send it back for another pass.",
                 "lead": "drafts and revises", "member": "critic", "min": 1},
    "debate": {"label": "Debate", "hint": "Members argue different sides; this agent reads the exchange and rules.",
               "lead": "decides", "member": "side", "min": 2},
    "coordinator": {"label": "Coordinator", "hint": "This agent decides which members to call and what to ask each, then combines what comes back.",
                    "lead": "routes and combines", "member": "specialist", "min": 1},
}
assert set(INFO) == set(PATTERNS)


def layout(pattern: str, lead: str, members: list[str]) -> list[list[dict[str, str]]]:
    """The run as columns (what runs together is one column; columns run left to right): the picture the UI draws."""
    m = lambda role: [{"id": x, "role": INFO[pattern]["member"] or role} for x in members]   # noqa: E731
    if pattern == "single" or not members:
        return [[{"id": lead, "role": "lead"}]]
    if pattern == "sequential":
        return [[c] for c in m("stage")] + [[{"id": lead, "role": "lead"}]]
    if pattern == "parallel":
        return [m("worker"), [{"id": lead, "role": "lead"}]]
    if pattern == "critique":
        return [[{"id": lead, "role": "lead"}]] + [[c] for c in m("critic")]
    if pattern == "debate":
        return [m("side"), [{"id": lead, "role": "lead"}]]
    return [[{"id": lead, "role": "lead"}], m("specialist"), [{"id": lead, "role": "lead"}]]   # coordinator: routes, members run, combines


def team_for(lead: RoleSpec, members: list[RoleSpec], task: str, *, source: str | None = None) -> TeamSpec:
    """The `TeamSpec` that runs `lead` with `members` in its pattern. `lead` must have `pattern != "single"` and at least `MIN_MEMBERS` members."""
    clean = []
    for r in [lead, *members]:
        c = RoleSpec.from_dict({**r.to_dict(), "base_id": r.base_id or r.role_id, "pattern": "single", "members": []})   # depth one
        c.persona_prompt = c.persona_prompt.replace("{task}", task[:MAX_TASK_IN_PERSONA])
        c.deliverable = c.deliverable.replace("{task}", task[:MAX_TASK_IN_PERSONA])
        clean.append(c)
    lead_c, mem = clean[0], clean[1:]
    ids = [x.role_id for x in mem]
    pat = lead.pattern
    if pat == "sequential":
        shape, edges = "pipeline", {"order": [*ids, lead_c.role_id]}
    elif pat == "critique":
        shape, edges = "pipeline", {"order": [lead_c.role_id, *ids]}
    elif pat == "parallel":
        shape, edges = "fanout_join", {"join": lead_c.role_id}
    elif pat == "debate":
        shape, edges = "debate", {"sides": ids, "decider": lead_c.role_id, "rounds": lead.rounds}
    elif pat == "coordinator":
        shape, edges = "coordinator", {"lead": lead_c.role_id}
    else:
        raise ValueError(f"{lead.role_id} does not call other agents")
    caps = Caps(max_agents=len(clean), revisions=max(1, min(lead.rounds, Caps().revisions)))
    return TeamSpec(f"t_{uuid.uuid4().hex[:8]}", lead_c.title, shape, clean, edges, caps, source or f"agent:{lead.role_id}")
