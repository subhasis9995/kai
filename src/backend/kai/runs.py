"""Durable runs, generic across kinds (PC-19/C-R1): one `agent_run` table, one persistence + task-
supervision layer, shared by every long-running agent loop (browser today; routine/chat/desktop later).

`RunStore` owns the SQLite table, CRUD, the `RESUMABLE`/`ACTIVE` status vocabulary, and the bookkeeping
needed to supervise an in-flight run as an asyncio task (spawn/alive/join/aclose/cancel-flag). It does NOT
know how to actually drive a run forward - that "run one step forward" logic is agent-specific and stays
with the adapter (e.g. `browser.runs.BrowserRuns`), which hands `RunStore.spawn_task` the coroutine to
supervise and calls back into `RunStore.update`/`get` for persistence.

Migration: an earlier version of this code kept a browser-only `browser_run` table. If that table exists
and `agent_run` hasn't been populated yet, its rows are copied over once with `kind='browser'`. The old
table is left in place (never dropped) so the migration is safe to re-run and never loses data.
"""
from __future__ import annotations

import asyncio
import datetime
import enum
import json
import logging
import uuid

from . import aio
from .errors import Conflict, NotFound
from .store import dbcall, ensure_column

SCHEMA = """
create table if not exists agent_run(
  id text primary key, kind text not null, goal text not null, status text not null, final text not null default '',
  history text not null default '[]', session_id text, review_id text, reason text not null default '',
  steps integer not null default 0, escalated integer not null default 0,
  tainted integer not null default 0, taint_sources text not null default '[]',
  trace text not null default '[]',
  created text not null, updated text not null);
"""
log = logging.getLogger("kai.runs")


class RunStatus(enum.StrEnum):
    """AG-3: the closed set of `agent_run.status` values. `work._RUN_STATUS` covers every member (test_work pins it)."""
    RUNNING = "running"
    AWAITING_PLAN = "awaiting_plan"
    AWAITING_REVIEW = "awaiting_review"
    NEEDS_USER = "needs_user"
    PAUSED = "paused"
    STALLED = "stalled"          # a loop guard stopped it (repeat, oscillation, same failure twice); detail in `reason`
    MAX_STEPS = "max_steps"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


ACTIVE = (RunStatus.RUNNING.value,)
RESUMABLE = tuple(s.value for s in (RunStatus.AWAITING_REVIEW, RunStatus.NEEDS_USER, RunStatus.PAUSED, RunStatus.STALLED,
                                     RunStatus.MAX_STEPS))
_ALIASES = {"failed": RunStatus.ERROR, "denied": RunStatus.ERROR}


def normalize_status(status: str) -> tuple[str, str]:
    """(closed-set status, detail for `reason`). `interrupted_*` loop statuses become `stalled` with the detail kept;
    `failed`/`denied` become `error`; anything else unknown becomes `error` (logged) - never an open vocabulary."""
    s = str(status or "")
    if s in RunStatus._value2member_map_:
        return s, ""
    if s.startswith("interrupted_"):
        return RunStatus.STALLED.value, s[len("interrupted_"):].replace("_", " ")
    if s in _ALIASES:
        return _ALIASES[s].value, ""
    log.warning("unknown run status %r recorded as error", s)
    return RunStatus.ERROR.value, f"unknown status {s[:40]}"


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


def _migrate_legacy_browser_run(conn):
    """One-time copy of the old browser-only table into the generic one, additive and idempotent: skipped
    once `agent_run` has any rows (either migrated already, or the app never had a `browser_run` table)."""
    tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    if "browser_run" not in tables:
        return
    if conn.execute("select count(*) from agent_run").fetchone()[0]:
        return
    legacy_cols = [r[1] for r in conn.execute("pragma table_info(browser_run)")]
    new_cols = {r[1] for r in conn.execute("pragma table_info(agent_run)")}
    cols = [c for c in legacy_cols if c != "kind" and c in new_cols]
    col_list = ",".join(cols)
    with conn:
        conn.execute(f"insert into agent_run({col_list},kind) select {col_list},'browser' from browser_run")


class RunStore:
    """Persistence + task supervision for durable agent runs, keyed by `id` and tagged by `kind`."""

    def __init__(self, store, bus=None):
        self.st, self.bus = store, bus
        self._tasks, self._cancel = {}, set()
        self._sup = aio.TaskSupervisor("runs")
        store.conn.executescript(SCHEMA)
        ensure_column(store.conn, "agent_run", "trace", "text not null default '[]'")
        ensure_column(store.conn, "agent_run", "auto_resumed", "integer not null default 0")
        ensure_column(store.conn, "agent_run", "step_limit", "integer not null default 0")      # PB-19: 0 = use the setting
        ensure_column(store.conn, "agent_run", "agent_ms", "integer not null default 0")        # PB-19: agent time, waits excluded
        ensure_column(store.conn, "agent_run", "cycles", "integer not null default 0")          # PB-21: how many times it was driven
        ensure_column(store.conn, "agent_run", "approvals", "integer not null default 0")       # PB-21: reviews decided for this run
        ensure_column(store.conn, "agent_run", "origin", "text not null default ''")       # PB-23: where the run was asked for, e.g. chat:<id>
        ensure_column(store.conn, "agent_run", "start_tier", "text not null default ''")        # PB-20: local | claude, decided once
        ensure_column(store.conn, "agent_run", "allowed_domains", "text not null default '[]'")  # PB-06: per-run interact allowance
        ensure_column(store.conn, "agent_run", "plan", "text not null default ''")                # PD-60: JSON plan, '' = none
        # AG-6 resume state (S4 fills them at pause time; Phase 2 resumes from them)
        ensure_column(store.conn, "agent_run", "tools_json", "text not null default '[]'")        # the brain's tool picks
        ensure_column(store.conn, "agent_run", "playbook", "text not null default ''")            # approved-skill playbook
        ensure_column(store.conn, "agent_run", "convo_ref", "text not null default ''")           # conversation the run belongs to
        ensure_column(store.conn, "agent_run", "ctx_json", "text not null default '{}'")          # Ctx: domain, grants, account, task_id
        ensure_column(store.conn, "agent_run", "steps_used", "integer not null default 0")        # step budget used before the pause
        ensure_column(store.conn, "agent_run", "journey_id", "text not null default ''")          # journey to finish on continue
        ensure_column(store.conn, "agent_run", "reason", "text not null default ''")              # AG-3: why it waits / stalled
        _migrate_legacy_browser_run(store.conn)

    # ---- persistence
    @dbcall
    def get(self, rid: str) -> dict:
        r = self.st.conn.execute("select * from agent_run where id=?", (rid,)).fetchone()
        if r is None:
            raise NotFound(f"run {rid} not found")
        d = dict(r)
        d["history"] = json.loads(d["history"])
        d["taint_sources"] = json.loads(d["taint_sources"])
        d["trace"] = json.loads(d.get("trace") or "[]")
        d["allowed_domains"] = json.loads(d.get("allowed_domains") or "[]")
        d["plan"] = json.loads(d["plan"]) if d.get("plan") else None
        d["tools_json"] = json.loads(d.get("tools_json") or "[]")
        d["ctx_json"] = json.loads(d.get("ctx_json") or "{}")
        return d

    @dbcall
    def list(self, kind: str | None = None, limit: int = 50) -> list[dict]:
        if kind is None:
            rows = self.st.conn.execute("select id from agent_run order by created desc limit ?", (limit,))
        else:
            rows = self.st.conn.execute(
                "select id from agent_run where kind=? order by created desc limit ?", (kind, limit))
        return [self._summary(self.get(r["id"])) for r in rows]

    @staticmethod
    def _summary(d):
        return {k: v for k, v in d.items() if k not in ("history", "trace", "plan", "tools_json", "ctx_json", "playbook")}

    @staticmethod
    def _closed(cols: dict) -> dict:
        """AG-3: every status written goes through `normalize_status`; a stalled detail lands in `reason` unless set."""
        if "status" in cols:
            cols["status"], detail = normalize_status(cols["status"])
            if detail and not cols.get("reason"):
                cols["reason"] = detail
        return cols

    def create(self, kind: str, goal: str, **extra_cols) -> str:
        extra_cols = self._closed(dict(extra_cols))
        rid = uuid.uuid4().hex[:12]
        cols = {"id": rid, "kind": kind, "goal": goal[:2000], "status": "running",
                "created": _now(), "updated": _now(), **extra_cols}
        names = ",".join(cols)
        qs = ",".join("?" for _ in cols)
        vals = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in cols.values()]
        with self.st.conn:
            self.st.conn.execute(f"insert into agent_run({names}) values({qs})", vals)
        return rid

    async def acreate(self, kind: str, goal: str, **extra_cols) -> str:
        return await aio.run_blocking(self.create, kind, goal, **extra_cols)

    def update(self, rid, **cols):
        cols = self._closed(cols)
        cols["updated"] = _now()
        sets = ",".join(f"{k}=?" for k in cols)
        vals = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in cols.values()]
        with self.st.conn:
            self.st.conn.execute(f"update agent_run set {sets} where id=?", (*vals, rid))
        if self.bus:
            d = self.get(rid)
            self.bus.publish(d["kind"], self._summary(d))

    async def aupdate(self, rid, **cols):
        await aio.run_blocking(lambda: self.update(rid, **cols))

    # ---- task supervision (persistence-agnostic: the caller owns the actual "drive one run" coroutine)
    def alive(self, rid: str) -> bool:
        t = self._tasks.get(rid)
        return t is not None and not t.done()

    def alive_count(self) -> int:
        return sum(1 for rid in self._tasks if self.alive(rid))

    def is_cancelled(self, rid: str) -> bool:
        return rid in self._cancel

    def flag_cancel(self, rid: str):
        self._cancel.add(rid)

    def spawn_task(self, rid, coro, name=None):
        self._tasks[rid] = self._sup.spawn(coro, name=name or f"run-{rid}")
        return self._tasks[rid]

    @dbcall
    def cancel(self, rid: str) -> dict:
        """Ask the run to stop at its next tool boundary. If it isn't (or is no longer) a live task, it's
        marked cancelled immediately; a live task notices the cancel flag cooperatively."""
        r = self.get(rid)
        if r["status"] in ("done", "error", "cancelled"):
            raise Conflict(f"run is already {r['status']}")
        self._cancel.add(rid)
        if not self.alive(rid):
            self.update(rid, status="cancelled")
        return self.get(rid)

    async def join(self, rid, seconds=60):
        """Wait (bounded) for a run's task to end. Cancelling the waiter does not cancel the run."""
        t = self._tasks.get(rid)
        if t is not None and not t.done():
            await asyncio.wait({t}, timeout=seconds)

    async def aclose(self, grace: float = 5.0):
        """Shutdown: flag every live run as cancelled, then cancel its task (leaves nothing running)."""
        self._cancel.update(rid for rid in self._tasks if self.alive(rid))
        await self._sup.cancel_all(grace)
