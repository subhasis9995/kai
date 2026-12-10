"""Goals with milestones (A-GL1). Extends the existing `goal` table (kept as-is) with milestones, a target
date and `goal_link` (shared with `goal_tracker.GoalTracker`, C-T7 - task links live here too, not in a
separate table). Progress comes from milestones when there are any."""
from __future__ import annotations

import datetime
import logging
import sqlite3

from ..errors import NotFound, Validation
from ..store import dbcall, ensure_column

log = logging.getLogger("kai.goals.plus")
SCHEMA = """
create table if not exists goal_milestone(
  id integer primary key autoincrement, goal_id integer not null, title text not null, due text not null default '',
  status text not null default 'open', done_at text, ord integer not null default 0);
create index if not exists goal_ms_goal on goal_milestone(goal_id);
create table if not exists goal_link(
  goal_id integer not null, kind text not null, ref text not null, primary key(goal_id, kind, ref));
"""
STATUSES = ("active", "paused", "completed", "archived")
LINK_KINDS = ("task", "watch", "idea", "routine", "document", "note")
MAX_MILESTONES = 30


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


def _date(s: str, what: str) -> str:
    if not s:
        return ""
    try:
        return datetime.date.fromisoformat(s[:10]).isoformat()
    except ValueError as e:
        raise Validation(f"{what} must be a date like 2026-12-31") from e


def goal_progress(conn, gid: int, stored: float = 0.0) -> dict:
    """THE progress rule, shared by `Goals` (milestones) and `goal_tracker.GoalTracker` (linked tasks) so the two writers of
    the `goal` table can never disagree again:
      - a goal with milestones: progress = share of milestones done; complete only when every milestone is done
        (finished linked tasks never complete a goal that still has open milestones);
      - otherwise: progress = share of linked tasks (`goal_link` kind='task') whose task is Done;
      - neither: the stored value, never complete.
    -> {"progress", "source": "milestones"|"tasks"|"none", "complete", "open_milestones"}"""
    try:                                     # PTR-20: a pursued thread's plan steps replace milestones; dropped steps do not count
        steps = conn.execute("select state from plan_step where goal_id=? and state!='dropped'", (gid,)).fetchall()
    except sqlite3.OperationalError:
        steps = []
    if steps:
        done = sum(1 for s in steps if s["state"] == "done")
        return {"progress": round(done / len(steps), 3), "source": "steps", "complete": done == len(steps), "open_milestones": len(steps) - done}
    try:
        ms = conn.execute("select status from goal_milestone where goal_id=?", (gid,)).fetchall()
    except sqlite3.OperationalError:   # GoalTracker alone: the milestone table is not created yet
        ms = []
    if ms:
        done = sum(1 for m in ms if m["status"] == "done")
        return {"progress": round(done / len(ms), 3), "source": "milestones", "complete": done == len(ms), "open_milestones": len(ms) - done}
    try:
        tasks = conn.execute("select t.status from goal_link gl left join task t on t.id = cast(gl.ref as integer) "
                             "where gl.goal_id=? and gl.kind='task'", (gid,)).fetchall()
    except sqlite3.OperationalError:   # no task table in this store
        tasks = []
    if tasks:
        done = sum(1 for t in tasks if t["status"] == "Done")
        return {"progress": round(done / len(tasks), 3), "source": "tasks", "complete": done == len(tasks), "open_milestones": 0}
    return {"progress": float(stored or 0.0), "source": "none", "complete": False, "open_milestones": 0}


class Goals:
    def __init__(self, store, tracker=None, audit=None, today=datetime.date.today):
        self.st, self.tracker, self.audit, self.today = store, tracker, audit, today
        store.conn.executescript("""create table if not exists goal(
          id integer primary key autoincrement, title text not null, description text default '', status text default 'active',
          progress real default 0.0, created_at text not null, updated_at text not null);""")
        store.conn.executescript(SCHEMA)
        for col in ("target_date", "outcome", "thread_id"):                  # thread_id: the thread this goal belongs to (ADR-022)
            ensure_column(store.conn, "goal", col, "text not null default ''")

    # ---- create / update
    @dbcall
    def create(self, title: str, outcome: str = "", target_date: str = "", milestones: list | None = None, thread_id: str = "") -> dict:
        title = (title or "").strip()
        if not title or len(title) > 120:
            raise Validation("a goal needs a title (max 120 characters)")
        target = _date(target_date, "target date")
        ms = milestones or []
        if len(ms) > MAX_MILESTONES:
            raise Validation(f"at most {MAX_MILESTONES} milestones")
        now = _now()
        with self.st.conn:
            cur = self.st.conn.execute(
                "insert into goal(title,description,status,progress,created_at,updated_at,target_date,outcome) values(?,?,?,?,?,?,?,?)",
                (title, outcome[:500], "active", 0.0, now, now, target, outcome[:500]))
            gid = cur.lastrowid
            if thread_id:
                self.st.conn.execute("update goal set thread_id=? where id=?", (thread_id, gid))
            for i, m in enumerate(ms):
                mt = (m.get("title") if isinstance(m, dict) else str(m) or "").strip()
                if not mt:
                    raise Validation("a milestone needs a title")
                due = _date((m.get("due") if isinstance(m, dict) else "") or "", "milestone date")
                self.st.conn.execute("insert into goal_milestone(goal_id,title,due,ord) values(?,?,?,?)", (gid, mt[:160], due, i))
        self._audit("goal.create", str(gid))
        return self.get(gid)

    @dbcall
    def update(self, gid: int, *, title=None, outcome=None, target_date=None) -> dict:
        g = self._row(gid)
        with self.st.conn:
            self.st.conn.execute("update goal set title=?, outcome=?, description=?, target_date=?, updated_at=? where id=?",
                                 ((title or g["title"]).strip()[:120], (outcome if outcome is not None else g["outcome"])[:500],
                                  (outcome if outcome is not None else g["outcome"])[:500],
                                  _date(target_date, "target date") if target_date is not None else g["target_date"], _now(), gid))
        return self.get(gid)

    @dbcall
    def set_status(self, gid: int, status: str) -> dict:
        if status not in STATUSES:
            raise Validation(f"status must be one of {STATUSES}")
        self._row(gid)
        with self.st.conn:
            self.st.conn.execute("update goal set status=?, updated_at=? where id=?", (status, _now(), gid))
        self._audit("goal.status", str(gid), meta={"status": status})
        return self.get(gid)

    @dbcall
    def add_milestone(self, gid: int, title: str, due: str = "") -> dict:
        g = self._row(gid)
        n = self.st.conn.execute("select count(*) n from goal_milestone where goal_id=?", (gid,)).fetchone()["n"]
        if n >= MAX_MILESTONES:
            raise Validation(f"at most {MAX_MILESTONES} milestones")
        if not title.strip():
            raise Validation("a milestone needs a title")
        d = _date(due, "milestone date")
        with self.st.conn:
            self.st.conn.execute("insert into goal_milestone(goal_id,title,due,ord) values(?,?,?,?)", (gid, title.strip()[:160], d, n))
            if g["status"] == "completed":   # new work re-opens a finished goal
                self.st.conn.execute("update goal set status='active', updated_at=? where id=?", (_now(), gid))
        return self.get(gid)

    @dbcall
    def set_milestone(self, mid: int, done: bool) -> dict:
        m = self.st.conn.execute("select * from goal_milestone where id=?", (mid,)).fetchone()
        if m is None:
            raise NotFound("milestone not found")
        with self.st.conn:
            self.st.conn.execute("update goal_milestone set status=?, done_at=? where id=?", ("done" if done else "open", _now() if done else None, mid))
        g = self.get(m["goal_id"])
        if g["milestones"] and g["progress"] >= 1.0 and g["status"] == "active":
            self.set_status(g["id"], "completed")
            self._remember_done(g)
        elif not done and g["status"] == "completed":
            self.set_status(g["id"], "active")
        return self.get(m["goal_id"])

    @dbcall
    def link(self, gid: int, kind: str, ref: str):
        if kind not in LINK_KINDS:
            raise Validation(f"link kind must be one of {LINK_KINDS}")
        self._row(gid)
        with self.st.conn:
            self.st.conn.execute("insert or ignore into goal_link(goal_id,kind,ref) values(?,?,?)", (gid, kind, str(ref)))

    @dbcall
    def unlink(self, gid: int, kind: str, ref: str):
        with self.st.conn:
            self.st.conn.execute("delete from goal_link where goal_id=? and kind=? and ref=?", (gid, kind, str(ref)))

    # ---- read
    def _row(self, gid: int):
        r = self.st.conn.execute("select * from goal where id=?", (gid,)).fetchone()
        if r is None:
            raise NotFound(f"goal {gid} not found")
        return r

    @dbcall
    def get(self, gid: int) -> dict:
        g = dict(self._row(gid))
        ms = [dict(r) for r in self.st.conn.execute("select * from goal_milestone where goal_id=? order by ord, id", (gid,))]
        today = self.today().isoformat()
        for m in ms:
            m["overdue"] = m["status"] != "done" and bool(m["due"]) and m["due"] < today
        g["milestones"] = ms
        g["links"] = [dict(r) for r in self.st.conn.execute("select kind, ref from goal_link where goal_id=? order by kind, ref", (gid,))]
        g["progress"] = goal_progress(self.st.conn, gid, g.get("progress") or 0.0)["progress"]
        g["overdue"] = sum(1 for m in ms if m["overdue"])
        nxt = [m for m in ms if m["status"] != "done"]
        g["next_milestone"] = nxt[0] if nxt else None
        g["days_left"] = (datetime.date.fromisoformat(g["target_date"]) - self.today()).days if g["target_date"] else None
        return g

    @dbcall
    def list(self, status: str | None = None) -> list[dict]:
        sql, a = "select id from goal", []
        if status:
            sql += " where status=?"
            a.append(status)
        return [self.get(r["id"]) for r in self.st.conn.execute(sql + " order by id desc", a)]

    @dbcall
    def stalled(self, days=14) -> list[dict]:
        """Active goals with no update for `days` days (input for Ideas)."""
        cut = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).isoformat()
        return [self.get(r["id"]) for r in self.st.conn.execute("select id from goal where status='active' and updated_at<?", (cut,))]

    def _remember_done(self, g: dict):
        try:
            cortex = getattr(self.tracker, "cortex", None)
            if cortex:
                cortex.remember_episodic(f"goal:{g['id']}", f"Goal '{g['title']}' completed.", g.get("outcome", ""))
        except Exception:  # noqa: BLE001 - memory is a nicety, never blocks completion
            log.warning("could not record goal completion", exc_info=True)

    def _audit(self, action, target, meta=None):
        if self.audit:
            self.audit.record("user", action, target, meta=meta)
