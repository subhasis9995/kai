"""PTM-50/51/53: the learning loop (SPEC-teams TM-I5, TM-I6).

After a run: every attached library skill and every saved role used gets `record_use(success)`. A drafted role seen in two runs (same
signature) or a repeatable task that worked twice produces a *save offer* - never a save: only a person's command saves anything."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .store import TeamStore

SIMILAR = 0.6


@dataclass
class Offer:
    kind: str            # "agent" | "skill"
    name: str
    text: str            # what to say to the user
    command: str         # the command that does it (a person's action)


def record_outcomes(run: dict, members: list[dict], skills_lib=None, agents_lib=None) -> dict[str, list[str]]:
    """`record_use` for each library skill and saved role that took part. Ephemeral and drafted items are not recorded (they have no history)."""
    team, done = run["team"], {m["role_id"]: m["status"] == "done" for m in members}
    recorded: dict[str, list[str]] = {"skills": [], "agents": []}
    for r in team.roles:
        ok = done.get(r.role_id)
        if ok is None or all(m["status"] in ("skipped", "cancelled") for m in members if m["role_id"] == r.role_id):
            continue
        if agents_lib is not None and r.base_id and r.origin in ("library", "adapted"):
            try:
                agents_lib.record_use(r.base_id, ok)
                recorded["agents"].append(r.base_id)
            except Exception:  # noqa: BLE001, S110 - a role deleted mid-run has no record to update
                pass
        if skills_lib is not None:
            ephemeral = {s.name for s in team.ephemeral_skills}
            for s in r.skills:
                if s in ephemeral:
                    continue
                try:
                    skills_lib.record_use(s, ok)
                    recorded["skills"].append(s)
                except Exception:  # noqa: BLE001, S110
                    pass
    return recorded


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower())}


def _similar(a: str, b: str) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    return bool(ta and tb) and len(ta & tb) / max(1, min(len(ta), len(tb))) >= SIMILAR


def agent_offers(store: TeamStore, run: dict, members: list[dict]) -> list[Offer]:
    """A drafted role that did its job and has the same signature as one from an earlier finished run: offer to save it."""
    out = []
    for m in members:
        if m["origin"] != "drafted" or m["status"] != "done":
            continue
        n = store.st.conn.execute("select count(*) c from team_member where signature=? and origin='drafted' and status='done' and run_id<>?",
                                  (m["signature"], run["run_id"])).fetchone()["c"]
        if n >= 1:
            r = run["team"].role(m["role_id"])
            out.append(Offer("agent", m["role_id"], f"I drafted the agent `{m['role_id']}` again ({n + 1} runs now). Save it so it is always available?",
                             f"/agent promote {run['run_id']} {m['role_id']}"))
            _ = r
    return out


def skill_offer(store: TeamStore, run: dict) -> Offer | None:
    """A task that worked as a team at least twice (this run plus one earlier similar, finished run) looks like a repeatable procedure."""
    if run["status"] not in ("done", "partial"):
        return None
    for other in store.list_runs(limit=60):
        if other["run_id"] != run["run_id"] and other["status"] == "done" and _similar(other["task_text"], run["task_text"]):
            return Offer("skill", run["run_id"], "You have asked for something like this before and it worked. Save the procedure as a skill?",
                         f"/team save-skill {run['run_id']}")
    return None


MIN_USES, LOW_RATE = 5, 0.6


def improve_offers(run: dict, skills_lib=None, agents_lib=None) -> list[Offer]:
    """PTM-52: a saved skill or role that took part in this run and keeps failing (success rate under 0.6 after 5+ uses) gets an
    "improve it?" offer. The command is the revise flow of Skill Studio (`/skill edit`) or Agent Studio (`/agent edit`); a person sends it."""
    team, out, seen = run["team"], [], set()

    def weak(lib, name) -> dict | None:
        try:
            m = lib._meta(name)   # noqa: SLF001 - the library's own record of uses and success rate
        except Exception:  # noqa: BLE001
            return None
        return m if m and m.get("uses", 0) >= MIN_USES and m.get("success_rate", 1.0) < LOW_RATE else None

    ephemeral = {s.name for s in team.ephemeral_skills}
    for r in team.roles:
        if agents_lib is not None and r.base_id and r.origin in ("library", "adapted") and ("agent", r.base_id) not in seen and (m := weak(agents_lib, r.base_id)):
            seen.add(("agent", r.base_id))
            out.append(Offer("improve", r.base_id, f"The agent `{r.base_id}` succeeds only {m['success_rate']:.0%} of the time over {m['uses']} runs. Improve it?",
                             f"/agent edit {r.base_id} fix the steps that fail most often"))
        for s in r.skills:
            if skills_lib is not None and s not in ephemeral and ("skill", s) not in seen and (m := weak(skills_lib, s)):
                seen.add(("skill", s))
                out.append(Offer("improve", s, f"The skill `{s}` succeeds only {m['success_rate']:.0%} of the time over {m['uses']} runs. Improve it?",
                                 f"/skill edit {s} fix the steps that fail most often"))
    return out
