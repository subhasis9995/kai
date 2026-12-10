"""A real to-do list (C-U4). Distinct from orchestrator Tasks (`store.py`'s `task` table - "jobs the agent is
running", e.g. a coder run or a browser task): this is the user's own personal list, a `todo` table with
`title, due, done, source, goal_id`. `goal_id` is a loose link to `automation/goals.py`'s `goal` table (this
to-do supports that goal) - no real FK constraint, mirroring how `goal_link` references ids elsewhere."""
from __future__ import annotations

import datetime
import logging

from ..errors import NotFound, Validation
from ..store import dbcall, ensure_column

log = logging.getLogger("kai.automation.todo")
SCHEMA = """
create table if not exists todo(
  id integer primary key autoincrement, title text not null, due text not null default '',
  done integer not null default 0, source text not null default '', goal_id integer,
  created_at text not null, done_at text);
create index if not exists todo_done on todo(done);
"""


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


class Todo:
    def __init__(self, store, audit=None):
        self.st, self.audit = store, audit
        store.conn.executescript(SCHEMA)
        # additive migration (C-U5): links a to-do to its Google Task counterpart and tracks the local
        # modification instant, so a Google Tasks sync pass can do last-write-wins per item.
        ensure_column(store.conn, "todo", "google_task_id", "text not null default ''")
        ensure_column(store.conn, "todo", "updated_at", "text not null default ''")

    @dbcall
    def add(self, title: str, due: str = "", source: str = "", goal_id: int | None = None) -> dict:
        title = (title or "").strip()
        if not title or len(title) > 200:
            raise Validation("a to-do needs a title (max 200 characters)")
        now = _now()
        with self.st.conn:
            cur = self.st.conn.execute(
                "insert into todo(title, due, done, source, goal_id, created_at, updated_at) values(?,?,?,?,?,?,?)",
                (title, due or "", 0, source or "", goal_id, now, now))
            tid = cur.lastrowid
        self._audit("todo.add", str(tid))
        return self._get(tid)

    @dbcall
    def list(self, done: bool | None = None) -> list[dict]:
        sql, args = "select id from todo", []
        if done is not None:
            sql += " where done=?"
            args.append(1 if done else 0)
        sql += " order by (due = '') asc, due asc, id desc"
        return [self._get(r["id"]) for r in self.st.conn.execute(sql, args)]

    @dbcall
    def done(self, tid: int) -> dict:
        """Marks a to-do complete. Idempotent - calling it again on an already-done item is not an error."""
        row = self._row(tid)
        if not row["done"]:
            now = _now()
            with self.st.conn:
                self.st.conn.execute("update todo set done=1, done_at=?, updated_at=? where id=?", (now, now, tid))
            self._audit("todo.done", str(tid))
        return self._get(tid)

    @dbcall
    def remove(self, tid: int) -> None:
        self._row(tid)
        with self.st.conn:
            self.st.conn.execute("delete from todo where id=?", (tid,))
        self._audit("todo.remove", str(tid))

    # ---- Google Tasks sync (C-U5)
    @dbcall
    def set_google_link(self, tid: int, google_task_id: str, updated_at: str) -> dict:
        """Links a to-do to its Google Task counterpart and aligns the local `updated_at` marker to the
        just-synced remote value, so an item that didn't change locally never looks "newer" on the next pass
        just because a previous sync touched the remote `updated` timestamp."""
        self._row(tid)
        with self.st.conn:
            self.st.conn.execute("update todo set google_task_id=?, updated_at=? where id=?", (google_task_id, updated_at, tid))
        return self._get(tid)

    @dbcall
    def apply_remote(self, tid: int, title: str, due: str, done: bool, updated_at: str) -> dict:
        """Overwrites a to-do's content from its Google Task counterpart: the remote side won a sync conflict."""
        row = self._row(tid)
        done_at = _now() if done and not row["done"] else row["done_at"]
        with self.st.conn:
            self.st.conn.execute("update todo set title=?, due=?, done=?, done_at=?, updated_at=? where id=?",
                                 (title, due or "", 1 if done else 0, done_at, updated_at, tid))
        return self._get(tid)

    # ---- read helpers
    def _row(self, tid: int):
        r = self.st.conn.execute("select * from todo where id=?", (tid,)).fetchone()
        if r is None:
            raise NotFound(f"to-do {tid} not found")
        return r

    def _get(self, tid: int) -> dict:
        d = dict(self._row(tid))
        d["done"] = bool(d["done"])
        return d

    def _audit(self, action, target, meta=None):
        if self.audit:
            self.audit.record("user", action, target, meta=meta)
