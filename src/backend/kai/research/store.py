"""Research report persistence and state transitions (R-2 / PR-05).

Same lifecycle as blog posts and study courses: a restart marks unfinished reports `interrupted`, each finished question (unit) and
section is checkpointed, and a terminal report (`ready`, `cancelled`) can never be moved again, so a late stage of a cancelled run
cannot revive it. `begin_deepen` is the one explicit way back from `ready` (the report keeps its text while it grows)."""
from __future__ import annotations

import datetime
import json
import secrets
from typing import Any

from ..errors import Conflict, NotFound, Validation
from ..store import dbcall, ensure_column

SCHEMA = """
create table if not exists research_report(
  id text primary key,
  session text not null default '',
  topic text not null,
  lens text not null default 'explainer',
  depth text not null default 'standard',
  status text not null default 'scoping',
  step text not null default '',
  title text not null default '',
  outline text not null default '[]',
  units text not null default '[]',
  sections_done text not null default '[]',
  report text not null default '{}',
  markdown text not null default '',
  version integer not null default 0,
  cost real not null default 0.0,
  error text not null default '',
  flags text not null default '{}',
  created_at text not null,
  updated_at text not null
);
create index if not exists idx_research_report_created on research_report(created_at desc);
create table if not exists research_source(
  report text not null,
  n integer not null,
  url text not null,
  title text not null default '',
  trust text not null default 'web',
  text text not null default '',
  primary key (report, n)
);
create table if not exists research_note(
  id integer primary key autoincrement,
  report text not null,
  unit text not null,
  n integer not null,
  kind text not null default 'fact',
  text text not null
);
create index if not exists idx_research_note_report on research_note(report, unit);
"""

STATUSES = {"scoping", "planning", "awaiting_plan", "researching", "synthesizing", "reviewing", "ready", "paused", "failed", "cancelled", "interrupted"}
ACTIVE = ("scoping", "planning", "researching", "synthesizing", "reviewing")
WAITING = ("awaiting_plan", "paused")
STOPPED = ("awaiting_plan", "paused", "failed", "interrupted")        # `resume` works from these
TERMINAL = ("ready", "cancelled")
JSON_COLS = ("outline", "units", "sections_done", "report", "flags")


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


def _decode(row) -> dict[str, Any]:
    d = dict(row)
    for k in JSON_COLS:
        d[k] = json.loads(d.get(k) or ("{}" if k in ("report", "flags") else "[]"))
    return d


class ResearchStore:
    def __init__(self, store):
        self.st = store
        with self.st.conn:
            self.st.conn.executescript(SCHEMA)
            for col, decl in (("flags", "text not null default '{}'"), ("version", "integer not null default 0")):
                ensure_column(self.st.conn, "research_report", col, decl)

    # ---- reports ---------------------------------------------------------------------------------------------------
    @dbcall
    def create_report(self, topic: str, lens: str, depth: str, session: str = "") -> str:
        rid = f"rsch_{secrets.token_hex(6)}"
        now = _now()
        with self.st.conn:
            self.st.conn.execute(
                "insert into research_report(id, session, topic, lens, depth, status, created_at, updated_at) values (?,?,?,?,?,?,?,?)",
                (rid, session, topic, lens, depth, "scoping", now, now),
            )
        return rid

    @dbcall
    def get_report(self, rid: str) -> dict[str, Any]:
        row = self.st.conn.execute("select * from research_report where id=?", (rid,)).fetchone()
        if not row:
            raise NotFound(f"research report {rid} not found")
        return _decode(row)

    @dbcall
    def list_reports(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.st.conn.execute("select * from research_report order by created_at desc limit ?", (limit,)).fetchall()
        return [_decode(r) for r in rows]

    @dbcall
    def update_report(self, rid: str, **fields) -> None:
        if not self.st.conn.execute("select 1 from research_report where id=?", (rid,)).fetchone():
            raise NotFound(f"research report {rid} not found")
        fields["updated_at"] = _now()
        for k in JSON_COLS:
            if k in fields and isinstance(fields[k], (dict, list)):
                fields[k] = json.dumps(fields[k])
        sets = ", ".join(f"{k}=?" for k in fields)
        with self.st.conn:
            self.st.conn.execute(f"update research_report set {sets} where id=?", [*fields.values(), rid])  # noqa: S608 - column names are ours

    @dbcall
    def move(self, rid: str, new_status: str, error: str = "") -> None:
        if new_status not in STATUSES:
            raise Validation(f"unknown status: {new_status}")
        cur = self.get_report(rid)
        if cur["status"] in TERMINAL and new_status != cur["status"]:
            raise Conflict(f"report is {cur['status']}; it cannot move to {new_status}")
        self.update_report(rid, status=new_status, error=error)

    @dbcall
    def set_step(self, rid: str, step: str) -> None:
        self.update_report(rid, step=step[:200])

    @dbcall
    def add_cost(self, rid: str, usd: float) -> None:
        with self.st.conn:
            self.st.conn.execute("update research_report set cost=round(cost+?, 6), updated_at=? where id=?", (usd, _now(), rid))

    @dbcall
    def reopen(self, rid: str, status: str = "researching", step: str = "Waiting to start") -> None:
        """Resume: a stopped report goes back to work; finished units and sections stay checkpointed."""
        with self.st.conn:
            self.st.conn.execute("update research_report set status=?, error='', step=?, updated_at=? where id=? and status not in ('ready','cancelled')",
                                 (status, step, _now(), rid))

    @dbcall
    def mark_interrupted(self) -> int:
        ph = ",".join("?" for _ in ACTIVE)
        with self.st.conn:
            cur = self.st.conn.execute(
                f"update research_report set status='interrupted', error='app restarted', updated_at=? where status in ({ph})",  # noqa: S608 - fixed names
                (_now(), *ACTIVE),
            )
        return cur.rowcount

    @dbcall
    def begin_deepen(self, rid: str) -> None:
        with self.st.conn:
            cur = self.st.conn.execute("update research_report set status='researching', error='', step='Adding to the report', updated_at=? where id=? and status='ready'",
                                       (_now(), rid))
        if not cur.rowcount:
            raise Conflict("Only a finished report can be deepened.")

    @dbcall
    def restore_ready(self, rid: str, error: str = "") -> None:
        with self.st.conn:
            self.st.conn.execute("update research_report set status='ready', error=?, step='Ready', updated_at=? where id=?", (error, _now(), rid))

    # ---- units (the questions) and sections ------------------------------------------------------------------------
    @dbcall
    def set_unit(self, rid: str, uid: str, **fields) -> None:
        """Atomic read-modify-write of one unit (parallel unit tasks never overwrite each other)."""
        units = self.get_report(rid)["units"]
        for u in units:
            if u["id"] == uid:
                u.update(fields)
        self.update_report(rid, units=units)

    @dbcall
    def add_units(self, rid: str, new: list[dict], outline: list[dict] | None = None) -> None:
        r = self.get_report(rid)
        self.update_report(rid, units=[*r["units"], *new], **({"outline": outline} if outline is not None else {}))

    @dbcall
    def remove_unit(self, rid: str, uid: str) -> None:
        r = self.get_report(rid)
        units = [u for u in r["units"] if u["id"] != uid]
        outline = [{**s, "units": [x for x in s["units"] if x != uid]} for s in r["outline"]]
        self.update_report(rid, units=units, outline=[s for s in outline if s["units"]])
        with self.st.conn:
            self.st.conn.execute("delete from research_note where report=? and unit=?", (rid, uid))

    @dbcall
    def mark_section_done(self, rid: str, sid: str) -> None:
        done = self.get_report(rid)["sections_done"]
        if sid not in done:
            self.update_report(rid, sections_done=[*done, sid])

    # ---- evidence --------------------------------------------------------------------------------------------------
    @dbcall
    def add_source(self, rid: str, url: str, title: str = "", trust: str = "web", text: str = "") -> int:
        """A page once per report; its number `n` is the `[n]` readers see."""
        key = url.split("#")[0].rstrip("/")
        for row in self.st.conn.execute("select n, url from research_source where report=?", (rid,)).fetchall():
            if row["url"].split("#")[0].rstrip("/") == key:
                return row["n"]
        n = (self.st.conn.execute("select coalesce(max(n),0)+1 from research_source where report=?", (rid,)).fetchone()[0])
        with self.st.conn:
            self.st.conn.execute("insert into research_source(report, n, url, title, trust, text) values (?,?,?,?,?,?)", (rid, n, url, title[:200], trust, text[:8000]))
        return n

    @dbcall
    def sources(self, rid: str, with_text: bool = False) -> list[dict[str, Any]]:
        cols = "n, url, title, trust" + (", text" if with_text else "")
        return [dict(r) for r in self.st.conn.execute(f"select {cols} from research_source where report=? order by n", (rid,)).fetchall()]  # noqa: S608

    @dbcall
    def add_note(self, rid: str, unit: str, n: int, text: str, kind: str = "fact") -> None:
        with self.st.conn:
            self.st.conn.execute("insert into research_note(report, unit, n, kind, text) values (?,?,?,?,?)", (rid, unit, n, kind, text[:700]))

    @dbcall
    def notes(self, rid: str, units: list[str] | None = None) -> list[dict[str, Any]]:
        rows = self.st.conn.execute("select unit, n, kind, text from research_note where report=? order by id", (rid,)).fetchall()
        return [dict(r) for r in rows if units is None or r["unit"] in units]

    @dbcall
    def clear_notes(self, rid: str, unit: str) -> None:
        with self.st.conn:
            self.st.conn.execute("delete from research_note where report=? and unit=?", (rid, unit))
