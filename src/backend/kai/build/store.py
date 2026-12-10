"""Build job persistence and state moves (SPEC-build BD-1, BD-L5 / PBD-01).

Same lifecycle as research reports: a restart marks unfinished jobs `interrupted`, a terminal job (`done`, `cancelled`) can never be
moved again, and `reopen` resumes a stopped one. Loop limits (BD-L1..L3) read their counters and attempt records from here, so a
restart never resets "3 tries": counters live in `flags.counters`, attempts in `flags.attempts`."""
from __future__ import annotations

import datetime
import json
import secrets
from typing import Any

from ..errors import Conflict, NotFound, Validation
from ..store import dbcall

SCHEMA = """
create table if not exists build_job(
  id text primary key,
  session text not null default '',
  title text not null default '',
  idea text not null,
  workspace text not null default '',
  status text not null default 'queued',
  phase text not null default 'bootstrap',
  step text not null default '',
  cost real not null default 0.0,
  error text not null default '',
  flags text not null default '{}',
  created_at text not null,
  updated_at text not null
);
create index if not exists idx_build_job_created on build_job(created_at desc);
"""

PHASES = ("bootstrap", "brief", "prd", "ux", "architecture", "stories", "build", "verify", "deliver")
STATUSES = {"queued", "running", "awaiting_approval", "paused", "blocked", "done", "failed", "cancelled", "interrupted"}
ACTIVE = ("queued", "running")
WAITING = ("awaiting_approval", "paused")
STOPPED = ("awaiting_approval", "paused", "blocked", "failed", "interrupted")      # `reopen` works from these
TERMINAL = ("done", "cancelled")
KEEP_ATTEMPTS = 3


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _decode(row) -> dict[str, Any]:
    d = dict(row)
    d["flags"] = json.loads(d.get("flags") or "{}")
    return d


class BuildStore:
    def __init__(self, store):
        self.st = store
        with self.st.conn:
            self.st.conn.executescript(SCHEMA)

    # ---- jobs ------------------------------------------------------------------------------------------------------
    @dbcall
    def create_job(self, idea: str, workspace: str = "", session: str = "", title: str = "") -> str:
        jid = f"bld_{secrets.token_hex(6)}"
        now = _now()
        with self.st.conn:
            self.st.conn.execute(
                "insert into build_job(id, session, title, idea, workspace, status, phase, created_at, updated_at) values (?,?,?,?,?,?,?,?,?)",
                (jid, session, (title or idea)[:80], idea, workspace, "queued", "bootstrap", now, now),
            )
        return jid

    @dbcall
    def get_job(self, jid: str) -> dict[str, Any]:
        row = self.st.conn.execute("select * from build_job where id=?", (jid,)).fetchone()
        if not row:
            raise NotFound(f"build job {jid} not found")
        return _decode(row)

    @dbcall
    def list_jobs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.st.conn.execute("select * from build_job order by created_at desc, rowid desc limit ?", (limit,)).fetchall()
        return [_decode(r) for r in rows]

    @dbcall
    def update_job(self, jid: str, **fields) -> None:
        if not self.st.conn.execute("select 1 from build_job where id=?", (jid,)).fetchone():
            raise NotFound(f"build job {jid} not found")
        fields["updated_at"] = _now()
        if isinstance(fields.get("flags"), dict):
            fields["flags"] = json.dumps(fields["flags"])
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.st.conn:
            self.st.conn.execute(f"update build_job set {sets} where id=?", [*fields.values(), jid])  # noqa: S608 - column names are ours

    @dbcall
    def move(self, jid: str, new_status: str, error: str = "") -> None:
        if new_status not in STATUSES:
            raise Validation(f"unknown status: {new_status}")
        cur = self.get_job(jid)
        if cur["status"] in TERMINAL and new_status != cur["status"]:
            raise Conflict(f"job is {cur['status']}; it cannot move to {new_status}")
        self.update_job(jid, status=new_status, error=error)

    @dbcall
    def set_phase(self, jid: str, phase: str, step: str = "") -> None:
        if phase not in PHASES:
            raise Validation(f"unknown phase: {phase}")
        self.update_job(jid, phase=phase, step=step[:200])

    @dbcall
    def set_step(self, jid: str, step: str) -> None:
        self.update_job(jid, step=step[:200])

    @dbcall
    def add_cost(self, jid: str, usd: float) -> None:
        with self.st.conn:
            self.st.conn.execute("update build_job set cost=round(cost+?, 6), updated_at=? where id=?", (usd, _now(), jid))

    @dbcall
    def reopen(self, jid: str, status: str = "running", step: str = "Waiting to start") -> None:
        """Resume: a stopped job goes back to work; phases, counters and the ticket tree on disk are kept."""
        with self.st.conn:
            self.st.conn.execute("update build_job set status=?, error='', step=?, updated_at=? where id=? and status not in ('done','cancelled')",
                                 (status, step, _now(), jid))

    @dbcall
    def mark_interrupted(self) -> int:
        ph = ",".join("?" for _ in ACTIVE)
        with self.st.conn:
            cur = self.st.conn.execute(
                f"update build_job set status='interrupted', error='app restarted', updated_at=? where status in ({ph})",  # noqa: S608 - fixed names
                (_now(), *ACTIVE),
            )
        return cur.rowcount

    # ---- flags, loop counters, attempt records ---------------------------------------------------------------------
    @dbcall
    def set_flags(self, jid: str, **fields) -> None:
        flags = self.get_job(jid)["flags"]
        flags.update(fields)
        self.update_job(jid, flags=flags)

    @dbcall
    def bump(self, jid: str, key: str) -> int:
        """Add one to a named counter (e.g. `rev:prd`, `story:1.1`) and return the new value."""
        flags = self.get_job(jid)["flags"]
        counters = flags.setdefault("counters", {})
        counters[key] = counters.get(key, 0) + 1
        self.update_job(jid, flags=flags)
        return counters[key]

    @dbcall
    def count(self, jid: str, key: str) -> int:
        return self.get_job(jid)["flags"].get("counters", {}).get(key, 0)

    @dbcall
    def reset_counter(self, jid: str, key: str) -> None:
        flags = self.get_job(jid)["flags"]
        flags.get("counters", {}).pop(key, None)
        self.update_job(jid, flags=flags)

    @dbcall
    def record_attempt(self, jid: str, key: str, record: dict) -> None:
        """Keep the newest few attempts of a story for the stall rule (same blocked_reason, same or empty diff)."""
        flags = self.get_job(jid)["flags"]
        att = flags.setdefault("attempts", {})
        att[key] = [*att.get(key, []), record][-KEEP_ATTEMPTS:]
        self.update_job(jid, flags=flags)

    @dbcall
    def attempts(self, jid: str, key: str) -> list[dict]:
        return self.get_job(jid)["flags"].get("attempts", {}).get(key, [])

    @dbcall
    def clear_attempts(self, jid: str, key: str) -> None:
        flags = self.get_job(jid)["flags"]
        flags.get("attempts", {}).pop(key, None)
        self.update_job(jid, flags=flags)
