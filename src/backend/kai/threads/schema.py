"""Thread tables (PTR-10, SPEC-threads THR-2). Additive: nothing existing is altered except one `thread_id` column on `note` and `goal`.

`thread_entry` is append-only. SQLite enforces it: no row can be deleted, and an update may touch only `text` (an erase leaves a tombstone
and the chain stays valid, because the chain covers `text_hash`) and `compressed` (a weekly summary marks covered entries). Every other
column, including the hashes, is frozen by trigger. Column names avoid the word `status` on purpose: `tests/test_work.py` classifies any
table that has one, and threads are not jobs."""
from __future__ import annotations

from ..store import ensure_column

SCHEMA = """
create table if not exists thread(
  id text primary key,
  ref integer not null unique,
  title text not null,
  stage text not null default 'captured',
  state text not null default 'open',
  resolution text not null default '',
  private integer not null default 0,
  parent_id text not null default '',
  pending text not null default '',
  rev integer not null default 1,
  created_at text not null,
  updated_at text not null,
  last_activity_at text not null,
  resolved_at text not null default '');
create index if not exists thread_state_idx on thread(state, stage, last_activity_at desc);
create index if not exists thread_parent_idx on thread(parent_id);
create table if not exists thread_entry(
  id integer primary key autoincrement,
  thread_id text not null,
  ts text not null,
  kind text not null,
  author text not null default 'user',
  actor text not null default 'user',
  origin text not null default 'chat',
  session text not null default '',
  message_id integer,
  run_id text not null default '',
  cid text not null default '',
  text text not null default '',
  text_hash text not null default '',
  refs text not null default '{}',
  cost real not null default 0,
  undo text not null default '',
  compressed integer not null default 0,
  prev_hash text not null default '',
  hash text not null);
create index if not exists thread_entry_thread_idx on thread_entry(thread_id, id);
create table if not exists thread_conversation(
  thread_id text not null,
  session text not null,
  role text not null default 'focus',
  since text not null,
  until text not null default '',
  is_primary integer not null default 0,
  primary key(thread_id, session, role));
create index if not exists thread_conversation_session_idx on thread_conversation(session);
create trigger if not exists thread_entry_no_delete before delete on thread_entry
begin select raise(abort, 'thread_entry is append-only'); end;
create trigger if not exists thread_entry_frozen before update on thread_entry
when new.id is not old.id or new.thread_id is not old.thread_id or new.ts is not old.ts or new.kind is not old.kind
  or new.author is not old.author or new.actor is not old.actor or new.origin is not old.origin or new.session is not old.session
  or new.message_id is not old.message_id or new.run_id is not old.run_id or new.cid is not old.cid
  or new.text_hash is not old.text_hash or new.refs is not old.refs or new.cost is not old.cost or new.undo is not old.undo
  or new.prev_hash is not old.prev_hash or new.hash is not old.hash
begin select raise(abort, 'thread_entry is append-only'); end;
"""

STAGES = ("captured", "shaped", "pursued")
STATES = ("open", "parked", "resolved")
RESOLUTIONS = ("", "done", "kept", "dropped")
ENTRY_KINDS = ("capture", "read", "state", "edit", "move", "ask", "answer", "result", "link", "summary", "offer", "erased")
AUTHORS = ("user", "kai", "system")


def _has_table(conn, name: str) -> bool:
    return conn.execute("select 1 from sqlite_master where type='table' and name=?", (name,)).fetchone() is not None


def _has_column(conn, table: str, column: str) -> bool:
    return column in {r["name"] for r in conn.execute(f"pragma table_info({table})").fetchall()}


def ensure_schema(store) -> None:
    """Create the thread tables and add `thread_id` to `note` and `goal` when those tables exist. Idempotent."""
    conn = store.conn
    conn.executescript(SCHEMA)
    with conn:
        for table in ("note", "goal"):
            if _has_table(conn, table):
                ensure_column(conn, table, "thread_id", "text not null default ''")
                conn.execute(f"create index if not exists {table}_thread_idx on {table}(thread_id)")
