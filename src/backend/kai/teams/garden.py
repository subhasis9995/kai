"""PG-01: the Garden read (docs/analysis/ANALYSIS-garden-2026-12-04.md). One cheap, read-only join of what Kai has learned to do:
skills (how), agents (who, carrying skills) and where each agent works (teams, `/build` phases). No model call, nothing written."""
from __future__ import annotations

import re

from ..build.personas import ROLE_OF_PHASE
from ..skillstudio.chat import WEAK_BELOW, WEAK_MIN_USES
from .overview import pipelines
from .playbooks import Playbooks

BUILT_IN_SOURCES = ("hand",)


def _origin(meta: dict) -> str:
    """chat = made through Skill Studio / Agent Studio or a chat command; built-in = shipped by hand; learned = anything else."""
    prov = meta.get("provenance") or {}
    if meta.get("source") in BUILT_IN_SOURCES or prov.get("created_by") == "kai":
        return "built-in"
    if meta.get("source") in ("studio", "chat") or prov.get("created_by") == "chat":
        return "chat"
    return "learned"


def _item(kind: str, row: dict, lib) -> dict:
    name = row["name"]
    prov = row.get("provenance") or {}
    uses, rate = int(row.get("uses") or 0), row.get("success_rate")
    try:
        staged = lib.pending_text(name) is not None
    except Exception:  # noqa: BLE001 - one unreadable item must not hide the rest
        staged = False
    return {"kind": kind, "name": name, "title": name, "description": row.get("description", ""), "status": row.get("status", ""),
            "version": row.get("version"), "uses": uses, "success_rate": rate, "last_used": row.get("last_used", ""), "risk": row.get("max_risk", ""),
            "origin": _origin(row), "created_at": prov.get("created_at", ""), "staged": staged,
            "weak": uses >= WEAK_MIN_USES and rate is not None and rate < WEAK_BELOW,
            "carries": [], "carried_by": [], "works_in": [], "tools": [], "pattern": "single", "members": [], "called_by": []}


def build(skills_lib, pb: Playbooks) -> dict:
    skills = [_item("skill", s, skills_lib) for s in (skills_lib.all_skills() if skills_lib is not None else [])]
    agents = [_item("agent", a, pb.agents) for a in pb.agents.all_skills()]
    roles = {r.role_id: r for r in pb.library_roles(active_only=False)}
    in_teams: dict[str, list[str]] = {}
    for t in pipelines(pb)["teams"]:
        for col in t["columns"]:
            for cell in col:
                label = f"{t['name']} team"
                if label not in in_teams.setdefault(cell["role_id"], []):
                    in_teams[cell["role_id"]].append(label)
    by_skill = {s["name"]: s for s in skills}
    by_agent = {a["name"]: a for a in agents}
    for a in agents:
        role = roles.get(a["name"])
        for m in (role.members if role is not None and role.pattern != "single" else []):
            if m in by_agent and a["name"] not in by_agent[m]["called_by"]:
                by_agent[m]["called_by"].append(a["name"])
    for a in agents:
        role = roles.get(a["name"])
        if role is not None:
            a["title"], a["tools"], a["carries"] = role.title or a["name"], list(role.tools), list(role.skills)
            a["risk"] = a["risk"] or role.risk_ceiling
            a["pattern"], a["members"] = role.pattern, list(role.members)
            for sk in role.skills:
                if sk in by_skill and a["name"] not in by_skill[sk]["carried_by"]:
                    by_skill[sk]["carried_by"].append(a["name"])
        a["works_in"] = in_teams.get(a["name"], []) + [f"build: {phase}" for phase, rid in ROLE_OF_PHASE.items() if rid == a["name"]]
    return {"agents": agents, "skills": skills}


# ---------------------------------------------------------------------------------------------- PG-03: last runs and their output
SKILL_RUN = re.compile(r"^/skill\s+run\s+([a-z0-9][a-z0-9_-]*)\s*(.*)$", re.S | re.I)
BACKGROUND_MARK = "--- Earlier in this chat"
MAX_OUTPUT = 4000


def _skill_runs(st, name: str, limit: int) -> list[dict]:
    """A skill run = a chat message sent with `/skill run <name>` and the first assistant message after it."""
    like = f"/skill run {name}%" if name else "/skill run %"
    out = []
    for r in st.conn.execute("select id, session, content, ts from chat_message where role='user' and content like ? order by id desc limit ?", (like, limit * 3)):
        m = SKILL_RUN.match(r["content"].strip())
        if not m or (name and m.group(1).lower() != name.lower()):
            continue
        a = st.conn.execute("select id, content from chat_message where session=? and id>? and role='assistant' order by id limit 1", (r["session"], r["id"])).fetchone()
        out.append({"id": f"m{r['id']}", "kind": "skill", "name": m.group(1), "task": m.group(2).strip(), "output": (a["content"] if a else "")[:MAX_OUTPUT],
                    "status": "answered" if a else "waiting", "cost_usd": 0.0, "at": r["ts"], "session": r["session"], "message_id": a["id"] if a else None})
    return out


def _agent_runs(st, team_store, name: str, limit: int) -> list[dict]:
    """An agent run = a one-member team run (`solo:<name>`); its answer is the chat message that carried this run's id."""
    out = []
    for run in team_store.list_runs(limit=200):
        src = run["team"].source
        if not src.startswith(("solo:", "agent:")) or (name and src.split(":", 1)[1] != name):
            continue
        msg = st.conn.execute("select id from chat_message where session=? and role='assistant' and meta like ? order by id desc limit 1",
                              (run["chat_id"], f"%{run['run_id']}%")).fetchone() if run["chat_id"] else None
        out.append({"id": run["run_id"], "kind": "agent", "name": src.split(":", 1)[1], "task": run["task_text"].split(BACKGROUND_MARK)[0].strip(),
                    "output": (run["result_text"] or run["error"] or "")[:MAX_OUTPUT], "status": run["status"], "cost_usd": run["cost_usd"], "at": run["created_at"],
                    "session": run["chat_id"], "message_id": msg["id"] if msg else None})
        if len(out) >= limit:
            break
    return out


def runs(st, team_store, kind: str = "", name: str = "", limit: int = 30) -> list[dict]:
    out = (_skill_runs(st, name, limit) if kind in ("", "skill") else []) + (_agent_runs(st, team_store, name, limit) if kind in ("", "agent") and team_store is not None else [])
    return sorted(out, key=lambda r: r["at"], reverse=True)[:limit]


def pending(skills_lib, pb: Playbooks, kind: str, name: str) -> str:
    """The text of a change waiting for approval ('' when there is none), so it can be read before it goes live (PG-04)."""
    lib = pb.agents if kind == "agent" else skills_lib
    if lib is None:
        return ""
    try:
        return lib.pending_text(name) or ""
    except Exception:  # noqa: BLE001 - an unknown or unreadable name has nothing staged
        return ""
