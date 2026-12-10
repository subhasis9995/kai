"""PTM-22: durable team runs in the app's one `Store` (SPEC-teams TM-D3).

`team_run` is a job (listed on the work board); `team_member` rows are the parts of that job, so their status is not a job of its own."""
from __future__ import annotations

import datetime
import json
import uuid
from typing import Any

from .spec import TeamSpec

SCHEMA = """
create table if not exists team_run(
  run_id text primary key,
  chat_id text not null default '',
  task_text text not null,
  team_json text not null,
  status text not null,
  step text not null default '',
  result_text text not null default '',
  error text not null default '',
  cost_usd real not null default 0,
  created_at text not null,
  updated_at text not null,
  ended_at text
);
create index if not exists ix_team_run_chat on team_run(chat_id, created_at);
create table if not exists team_member(
  run_id text not null,
  role_id text not null,
  status text not null,
  step text not null default '',
  cost_usd real not null default 0,
  result_json text,
  signature text not null default '',
  origin text not null default 'library',
  started_at text,
  ended_at text,
  primary key(run_id, role_id)
);
"""
RUN_STATUSES = ("planning", "awaiting_plan", "running", "done", "partial", "failed", "cancelled")
MEMBER_STATUSES = ("queued", "running", "done", "failed", "cancelled", "skipped")
TERMINAL_RUN = ("done", "partial", "failed", "cancelled")


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


class TeamStore:
    def __init__(self, store):
        self.st = store
        store.conn.executescript(SCHEMA)

    # ---- runs
    def create_run(self, chat_id: str, task_text: str, team: TeamSpec, status: str = "planning") -> str:
        run_id = f"tr_{uuid.uuid4().hex[:12]}"
        ts = _now()
        with self.st.conn:
            self.st.conn.execute("insert into team_run(run_id,chat_id,task_text,team_json,status,created_at,updated_at) values(?,?,?,?,?,?,?)",
                                 (run_id, chat_id, task_text, json.dumps(team.to_dict()), status, ts, ts))
            for r in team.roles:
                self.st.conn.execute("insert into team_member(run_id,role_id,status,signature,origin) values(?,?,?,?,?)",
                                     (run_id, r.role_id, "queued", r.signature, r.origin))
        return run_id

    def set_team(self, run_id: str, team: TeamSpec) -> None:
        with self.st.conn:
            self.st.conn.execute("update team_run set team_json=?, updated_at=? where run_id=?", (json.dumps(team.to_dict()), _now(), run_id))

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        r = self.st.conn.execute("select * from team_run where run_id=?", (run_id,)).fetchone()
        return self._run(r) if r else None

    @staticmethod
    def _run(r) -> dict[str, Any]:
        d = dict(r)
        d["team"] = TeamSpec.from_dict(json.loads(d.pop("team_json")))
        return d

    def list_runs(self, chat_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        q, args = "select * from team_run", ()
        if chat_id:
            q, args = q + " where chat_id=?", (chat_id,)
        rows = self.st.conn.execute(q + " order by created_at desc limit ?", (*args, limit)).fetchall()
        return [self._run(r) for r in rows]

    def set_status(self, run_id: str, status: str, *, step: str | None = None, error: str = "", result: str | None = None) -> None:
        if status not in RUN_STATUSES:
            raise ValueError(f"invalid team run status: {status}")
        ts = _now()
        with self.st.conn:
            self.st.conn.execute(
                "update team_run set status=?, step=coalesce(?, step), error=?, result_text=coalesce(?, result_text), updated_at=?, "
                "ended_at=case when ? then ? else ended_at end where run_id=?",
                (status, step, error, result, ts, status in TERMINAL_RUN, ts, run_id))

    def add_cost(self, run_id: str, usd: float) -> float:
        with self.st.conn:
            self.st.conn.execute("update team_run set cost_usd=cost_usd+?, updated_at=? where run_id=?", (float(usd), _now(), run_id))
        r = self.st.conn.execute("select cost_usd from team_run where run_id=?", (run_id,)).fetchone()
        return float(r["cost_usd"]) if r else 0.0

    # ---- members
    def members(self, run_id: str) -> list[dict[str, Any]]:
        out = []
        for r in self.st.conn.execute("select * from team_member where run_id=? order by rowid", (run_id,)).fetchall():
            d = dict(r)
            d["result"] = json.loads(d.pop("result_json")) if d.get("result_json") else None
            out.append(d)
        return out

    def update_member(self, run_id: str, role_id: str, *, status: str | None = None, step: str | None = None, cost: float | None = None,
                      result: Any = None) -> None:
        if status is not None and status not in MEMBER_STATUSES:
            raise ValueError(f"invalid team member status: {status}")
        ts = _now()
        with self.st.conn:
            self.st.conn.execute(
                "update team_member set status=coalesce(?, status), step=coalesce(?, step), cost_usd=cost_usd+coalesce(?, 0), "
                "result_json=coalesce(?, result_json), started_at=case when ?='running' and started_at is null then ? else started_at end, "
                "ended_at=case when ? in ('done','failed','cancelled','skipped') then ? else ended_at end where run_id=? and role_id=?",
                (status, step, cost, json.dumps(result) if result is not None else None, status, ts, status, ts, run_id, role_id))
