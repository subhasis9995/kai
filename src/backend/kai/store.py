"""SQLite persistence: tasks, traces, checkpoints. WAL; write-before-act, mark-after-act."""
import datetime
import json
import re
import sqlite3
import threading
import uuid
from pathlib import Path

from . import aio
from .states import TERMINAL, IllegalTransition, Status, can_transition

SCHEMA = """
create table if not exists task(
  id integer primary key autoincrement, channel text not null, sender text not null,
  message text not null, status text not null default 'Queued', plan text, result text,
  cloud_tokens integer not null default 0, created_at text not null, done_at text);
create table if not exists trace_step(
  task_id integer not null, seq integer not null, agent text, thought text, action text,
  observation text, ts text not null, primary key(task_id, seq));
create table if not exists checkpoint(
  task_id integer not null, step integer not null, output text, ts text not null,
  primary key(task_id, step));
create table if not exists feedback(
  id integer primary key autoincrement, task_id integer, verdict text, comment text, ts text);
create table if not exists skill(
  name text primary key, version integer default 1, status text default 'draft',
  uses integer default 0, success_rate real default 0, last_used text, source text);
create table if not exists lesson(
  id integer primary key autoincrement, skill_name text, task_id integer, text text, ts text);
create table if not exists setting(key text primary key, value text not null);
create table if not exists chat_session(
  id text primary key, title text not null default 'New chat', task_id integer,
  created_at text not null, updated_at text not null, archived integer not null default 0);
create table if not exists chat_message(
  id integer primary key autoincrement, session text not null, role text not null, kind text not null,
  content text not null, task_id integer, ts text not null);
create index if not exists chat_message_session on chat_message(session);
create table if not exists approval(
  id integer primary key autoincrement, kind text, ref text, status text default 'pending', decided_at text);
"""


def ensure_column(conn, table: str, column: str, decl: str) -> None:
    """Add `column` to `table` if an earlier version of the schema didn't have it yet (one `pragma table_info` read,
    then `alter table` only when needed). Shared by every module with its own additive migration (goals, browser
    runs, this store's `task`/`chat_message`), so the same one-time startup check isn't duplicated per caller."""
    if column not in {r[1] for r in conn.execute(f"pragma table_info({table})")}:
        conn.execute(f"alter table {table} add column {column} {decl}")


class BudgetExceeded(Exception):
    pass


class _Result:
    """Rows already fetched under the lock, so no cursor is ever shared between threads."""

    def __init__(self, rows, lastrowid, rowcount):
        self._rows, self.lastrowid, self.rowcount = rows, lastrowid, rowcount

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows, self._rows = self._rows, []
        return rows

    def __iter__(self):
        return iter(self.fetchall())


class LockedConn:
    """One sqlite connection shared by web, scheduler, learner and idle threads, serialised by an RLock.
    `with conn:` holds the lock for the whole transaction (commit / rollback on exit)."""

    def __init__(self, raw):
        self._raw, self._lock = raw, threading.RLock()

    def execute(self, sql, params=()):
        with self._lock:
            cur = self._raw.execute(sql, params)
            return _Result(cur.fetchall() if cur.description else [], cur.lastrowid, cur.rowcount)

    def executemany(self, sql, seq):
        with self._lock:
            cur = self._raw.executemany(sql, seq)
            return _Result([], cur.lastrowid, cur.rowcount)

    def executescript(self, script):
        with self._lock:
            self._raw.executescript(script)

    def commit(self):
        with self._lock:
            self._raw.commit()

    def __enter__(self):
        self._lock.acquire()
        return self

    def __exit__(self, et, ev, tb):
        try:
            self._raw.commit() if et is None else self._raw.rollback()
        finally:
            self._lock.release()
        return False


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


def dbcall(fn):
    """Marker for sqlite-touching methods. Stays synchronous for every caller (a coroutine handed to sync code on the loop
    broke callers); async code reaches these through `await store.a.x()` / `await store.atx(fn)`."""
    fn.__dbcall__ = True
    return fn


class _AsyncView:
    """`await store.a.get_task(id)`: runs the sync Store method on the blocking pool (never on the loop)."""

    def __init__(self, store):
        self._s = store

    def __getattr__(self, name):
        fn = getattr(self._s, name)

        async def call(*a, **k):
            return await aio.run_blocking(fn, *a, **k)
        return call


class Store:
    def __init__(self, path):
        self.a = _AsyncView(self)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(path, check_same_thread=False)  # noqa: TID251 - the one sanctioned connection; all use is off-loop (dbcall/atx/.a)
        raw.row_factory = sqlite3.Row
        raw.execute("pragma journal_mode=wal")
        raw.execute("pragma busy_timeout=10000")
        self.conn = LockedConn(raw)
        self.conn.executescript(SCHEMA)
        self._migrate()

    async def atx(self, fn):
        """Run `fn(conn)` in one transaction on the blocking pool (async callers; never touch `conn` on the loop)."""
        def run():
            with self.conn:
                return fn(self.conn)
        return await aio.run_blocking(run)

    def create_task(self, channel, sender, message, workspace=None, context=None) -> int:
        with self.conn:
            c = self.conn.execute(
                "insert into task(channel,sender,message,created_at,workspace,context) values(?,?,?,?,?,?)",
                (channel, sender, message, _now(), str(workspace or self.output_root()), context or None))
        return c.lastrowid

    # ---- output folders
    default_root = None  # set by the app (config workspace); Settings -> output_root overrides it

    def output_root(self) -> Path:
        v = self.get_setting("output_root")
        return Path(v) if v else Path(self.default_root or "workspace")

    def set_output_root(self, path):
        self.set_setting("output_root", str(path) if path else None)

    def task_workspace(self, tid) -> Path:
        """Folder holding this task's output. Legacy tasks (no column value) live in the default root."""
        t = self.get_task(tid)
        return Path(t["workspace"]) if t and t.get("workspace") else Path(self.default_root or "workspace")

    def get_task(self, tid):
        r = self.conn.execute("select * from task where id=?", (tid,)).fetchone()
        return dict(r) if r else None

    def transition(self, tid, new):
        cur = Status(self.get_task(tid)["status"])
        new = Status(new)
        if not can_transition(cur, new):
            raise IllegalTransition(f"{cur.value} -> {new.value}")
        with self.conn:
            self.conn.execute("update task set status=?, done_at=? where id=?",
                              (new.value, _now() if new in TERMINAL else None, tid))

    def set_plan(self, tid, steps):
        with self.conn:
            self.conn.execute("update task set plan=? where id=?", (json.dumps(steps), tid))

    def set_result(self, tid, result):
        with self.conn:
            self.conn.execute("update task set result=? where id=?", (result, tid))

    def add_trace(self, tid, agent, thought=None, action=None, observation=None):
        with self.conn:
            seq = self.conn.execute(
                "select coalesce(max(seq),0)+1 from trace_step where task_id=?", (tid,)).fetchone()[0]
            self.conn.execute("insert into trace_step values(?,?,?,?,?,?,?)",
                              (tid, seq, agent, thought, action, observation, _now()))

    def get_trace(self, tid):
        return [dict(r) for r in self.conn.execute(
            "select * from trace_step where task_id=? order by seq", (tid,))]

    def checkpoint(self, tid, step, output):
        with self.conn:  # first write wins: replays after a crash are no-ops
            self.conn.execute("insert or ignore into checkpoint values(?,?,?,?)",
                              (tid, step, output, _now()))

    def resume_point(self, tid):
        rows = self.conn.execute(
            "select step, output from checkpoint where task_id=? order by step", (tid,)).fetchall()
        plan = self.get_task(tid)["plan"]
        return {"next_step": len(rows), "outputs": [r["output"] for r in rows],
                "plan": json.loads(plan) if plan else []}

    def incomplete_tasks(self):
        skip = ["Queued"] + [s.value for s in TERMINAL]
        marks = ",".join("?" * len(skip))
        rows = self.conn.execute(f"select id from task where status not in ({marks}) order by id", skip)
        return [r[0] for r in rows]

    def add_tokens(self, tid, n):
        with self.conn:
            self.conn.execute("update task set cloud_tokens=cloud_tokens+? where id=?", (n, tid))

    def check_budget(self, tid, per_task):
        used = self.get_task(tid)["cloud_tokens"]
        if used >= per_task:
            raise BudgetExceeded(f"task {tid} used {used} >= {per_task}")

    def month_tokens(self):
        prefix = datetime.datetime.now(datetime.UTC).strftime("%Y-%m")
        return self.conn.execute("select coalesce(sum(cloud_tokens),0) from task where created_at like ?",
                                 (prefix + "%",)).fetchone()[0]

    def check_monthly_budget(self, limit):
        used = self.month_tokens()
        if used >= limit:
            raise BudgetExceeded(f"monthly tokens {used} >= {limit}")

    # ---- migrations
    def _migrate(self):
        ensure_column(self.conn, "task", "workspace", "text")
        ensure_column(self.conn, "task", "context", "text")
        ensure_column(self.conn, "chat_message", "client_id", "text")
        ensure_column(self.conn, "chat_message", "meta", "text")
        ensure_column(self.conn, "chat_session", "unread", "integer not null default 0")
        ensure_column(self.conn, "chat_session", "state", "text")   # working memory of the chat (chat_state.py)
        ensure_column(self.conn, "chat_session", "turn_started", "text")   # set while a detached turn runs (PI-31)
        self.conn.execute("create unique index if not exists ux_chat_client on chat_message(session, client_id) "
                          "where client_id is not null")
        self.conn.execute("delete from skill where name = 'learned-compose-step'")
        self.conn.commit()

    # ---- chat sessions
    def create_session(self, title="New chat", task_id=None, sid=None) -> str:
        sid = sid or uuid.uuid4().hex[:12]
        now = _now()
        with self.conn:
            self.conn.execute("insert into chat_session(id,title,task_id,created_at,updated_at) values(?,?,?,?,?)",
                              (sid, title, task_id, now, now))
        return sid

    def task_session(self, task_id) -> str:
        sid = f"task-{task_id}"
        if self.get_session(sid) is None:
            self.create_session(f"Task #{task_id}", task_id=task_id, sid=sid)
        return sid

    def get_session(self, sid):
        r = self.conn.execute("select * from chat_session where id=?", (sid,)).fetchone()
        return dict(r) if r else None

    def list_sessions(self):
        return [dict(r) for r in self.conn.execute(
            "select * from chat_session where archived=0 and task_id is null order by updated_at desc, rowid desc")]

    def rename_session(self, sid, title):
        title = (title or "").strip()[:80]
        if title:
            with self.conn:
                self.conn.execute("update chat_session set title=? where id=?", (title, sid))
                self.patch_session_state(sid, {"title_source": "user"})   # PCH-06: a name the user chose is never auto-replaced

    def set_auto_title(self, sid, title) -> bool:
        """PCH-06: replace the title with a generated one, unless the user named this chat. True when it changed."""
        title = " ".join((title or "").split())[:80]
        if not title:
            return False
        with self.conn:
            if self.get_session_state(sid).get("title_source") == "user":
                return False
            r = self.conn.execute("select title from chat_session where id=?", (sid,)).fetchone()
            if r is None or r[0] == title:
                return False
            self.conn.execute("update chat_session set title=? where id=?", (title, sid))
        return True

    def set_session_unread(self, sid, unread=True):
        with self.conn:
            self.conn.execute("update chat_session set unread=? where id=?", (1 if unread else 0, sid))

    def mark_turn(self, sid, running: bool):
        with self.conn:
            self.conn.execute("update chat_session set turn_started=? where id=?", (_now() if running else None, sid))

    def interrupted_turns(self):
        return [dict(r) for r in self.conn.execute("select id,title,turn_started from chat_session where turn_started is not null")]

    def get_session_state(self, sid) -> dict:
        r = self.conn.execute("select state from chat_session where id=?", (sid,)).fetchone()
        try:
            return json.loads(r[0]) if r and r[0] else {}
        except ValueError:
            return {}

    def set_session_state(self, sid, state: dict):
        with self.conn:
            self.conn.execute("update chat_session set state=? where id=?", (json.dumps(state), sid))

    def patch_session_state(self, sid, set: dict | None = None, pop=(), fn=None) -> dict:  # noqa: A002 - reads well at call sites
        """PCH-04: read-merge-write of the chat's working memory in ONE transaction (the connection lock is held throughout), so
        writers of different keys (summary, pending, last_run_ref, last_card) never erase each other. `fn(state)` may edit in place
        (or return a new dict) for read-then-decide updates. Returns the new state."""
        with self.conn:
            r = self.conn.execute("select state from chat_session where id=?", (sid,)).fetchone()
            try:
                state = json.loads(r[0]) if r and r[0] else {}
            except ValueError:
                state = {}
            for k in pop or ():
                state.pop(k, None)
            state.update(set or {})
            if fn is not None:
                state = fn(state) or state
            self.conn.execute("update chat_session set state=? where id=?", (json.dumps(state), sid))
        return state

    def archive_session(self, sid):
        with self.conn:
            self.conn.execute("update chat_session set archived=1 where id=?", (sid,))

    # ---- chat messages
    def add_chat(self, session, role, kind, content, task_id=None, client_id=None, meta=None) -> int:
        with self.conn:  # one transaction: check-then-insert must be atomic across threads
            return self._add_chat(session, role, kind, content, task_id, client_id, meta)

    def _add_chat(self, session, role, kind, content, task_id, client_id, meta) -> int:
        if self.get_session(session) is None:  # legacy string sessions (e.g. 'default')
            self.create_session(sid=session)
        if client_id:
            existing = self.get_chat_by_client(session, client_id)
            if existing:
                return existing["id"]
        with self.conn:
            c = self.conn.execute(
                "insert into chat_message(session,role,kind,content,task_id,ts,client_id,meta) values(?,?,?,?,?,?,?,?)",
                (session, role, kind, content, task_id, _now(), client_id, json.dumps(meta) if meta else None))
            self.conn.execute("update chat_session set updated_at=? where id=?", (_now(), session))
            if role == "user":  # auto-title from the first user message while the title is still a default (the model refines it later)
                self.conn.execute("update chat_session set title=? where id=? and title in ('New chat', 'Main conversation')",
                                  (self._title_from(content), session))
        return c.lastrowid

    @staticmethod
    def _title_from(text):
        t = " ".join(text.split())
        t = re.sub(r"^/\w+!?\s+", "", t) or t   # PCH-06: "/research X" is titled "X"
        return t if len(t) <= 48 else t[:47].rstrip() + "…"

    def get_chat(self, session, after_id=0):
        return [self._msg(r) for r in self.conn.execute(
            "select * from chat_message where session=? and id>? order by id", (session, after_id))]

    @staticmethod
    def _msg(r):
        d = dict(r)
        try:
            d["meta"] = json.loads(d["meta"]) if d.get("meta") else None
        except ValueError:
            d["meta"] = None
        return d

    def get_chat_by_client(self, session, client_id):
        r = self.conn.execute("select * from chat_message where session=? and client_id=?",
                              (session, client_id)).fetchone()
        return self._msg(r) if r else None

    def get_chat_message(self, mid):
        r = self.conn.execute("select * from chat_message where id=?", (mid,)).fetchone()
        return self._msg(r) if r else None

    def update_chat_meta(self, mid, patch: dict):
        """Merge `patch` into a message's meta (ADR-013: the background layout lands here). Keys set to None are removed."""
        with self.conn:
            r = self.conn.execute("select meta from chat_message where id=?", (mid,)).fetchone()
            if r is None:
                return None
            try:
                meta = json.loads(r[0]) if r[0] else {}
            except ValueError:
                meta = {}
            meta.update(patch)
            meta = {k: v for k, v in meta.items() if v is not None}
            self.conn.execute("update chat_message set meta=? where id=?", (json.dumps(meta) if meta else None, mid))
        return meta

    def update_chat(self, mid, kind=None, task_id=None, content=None):
        with self.conn:
            self.conn.execute("update chat_message set kind=coalesce(?,kind), task_id=coalesce(?,task_id), "
                              "content=coalesce(?,content) where id=?", (kind, task_id, content, mid))

    # ---- settings (local key/value, JSON encoded)
    def get_setting(self, key, default=None):
        r = self.conn.execute("select value from setting where key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def set_setting(self, key, value):
        with self.conn:
            self.conn.execute("insert into setting(key,value) values(?,?) "
                              "on conflict(key) do update set value=excluded.value", (key, json.dumps(value)))

    def delete_setting(self, key):
        with self.conn:
            self.conn.execute("delete from setting where key=?", (key,))
