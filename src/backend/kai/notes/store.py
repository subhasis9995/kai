"""Notes store and query layer (NT-1 / PNT-01)."""

import datetime
import json
import secrets
from typing import Any

from ..errors import NotFound, Validation
from ..store import dbcall, ensure_column
from .kinds import classify_note

STATUSES = ("open", "in_progress", "done", "archived")

SCHEMA = """
create table if not exists note(
  id text primary key,
  title text not null,
  body text not null default '',
  urls text not null default '[]',
  tags text not null default '[]',
  source text not null default 'chat',
  pinned integer not null default 0,
  google_task_id text not null default '',
  linked_job_id text not null default '',
  linked_job_kind text not null default '',
  session text not null default '',
  pending text not null default '',
  created_at text not null,
  updated_at text not null
);
create index if not exists idx_note_created on note(created_at desc);
create index if not exists idx_note_pinned on note(pinned desc, created_at desc);
"""


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


class NotesStore:
    def __init__(self, store):
        self.st = store
        with self.st.conn:
            self.st.conn.executescript(SCHEMA)
            ensure_column(self.st.conn, "note", "session", "text not null default ''")      # the chat the note was taken in
            ensure_column(self.st.conn, "note", "pending", "text not null default ''")      # an action Kai offered and waits for a yes on ('blog' | 'study')
            ensure_column(self.st.conn, "note", "thread_id", "text not null default ''")     # the thread this note belongs to (ADR-022)
            for col in ("kind", "do_on", "done_at"):                                       # what it is, the day to start it, when it was finished
                ensure_column(self.st.conn, "note", col, "text not null default ''")
            ensure_column(self.st.conn, "note", "status", "text not null default 'open'")
            self.st.conn.execute("update note set status='in_progress' where status='open' and linked_job_id!=''")        # notes from before statuses existed
            for r in self.st.conn.execute("select id, title, body from note where kind=''").fetchall():
                self.st.conn.execute("update note set kind=? where id=?", (classify_note(f"{r['title']} {r['body']}"), r["id"]))

    @dbcall
    def add_note(self, title: str, body: str = "", urls: list[str] | None = None, tags: list[str] | None = None, source: str = "chat", pinned: int = 0, session: str = "", pending: str = "", kind: str = "", do_on: str = "", thread_id: str = "") -> str:
        clean_title = (title or "").strip()
        if not clean_title:
            raise Validation("a note requires a title")
        nid = f"note_{secrets.token_hex(6)}"
        now = _now()
        urls_json = json.dumps(urls or [])
        tags_json = json.dumps(tags or [])
        with self.st.conn:
            self.st.conn.execute(
                """insert into note(
                    id, title, body, urls, tags, source, pinned,
                    google_task_id, linked_job_id, linked_job_kind, session, pending, kind, do_on, created_at, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (nid, clean_title, body or "", urls_json, tags_json, source or "chat", 1 if pinned else 0, "", "", "", session or "", pending or "",
                 kind or classify_note(f"{clean_title} {body or ''}"), do_on or "", now, now),
            )
            if thread_id:
                self.st.conn.execute("update note set thread_id=? where id=?", (thread_id, nid))
        return nid

    @dbcall
    def get_note(self, nid: str) -> dict[str, Any]:
        row = self.st.conn.execute("select * from note where id=?", (nid,)).fetchone()
        if not row:
            raise NotFound(f"note {nid!r} not found")
        d = dict(row)
        d["urls"] = json.loads(d["urls"] or "[]")
        d["tags"] = json.loads(d["tags"] or "[]")
        return d

    @dbcall
    def update_note(self, nid: str, **fields) -> None:
        row = self.st.conn.execute("select id from note where id=?", (nid,)).fetchone()
        if not row:
            raise NotFound(f"note {nid!r} not found")
        now = _now()
        fields["updated_at"] = now
        if "urls" in fields and isinstance(fields["urls"], (list, tuple)):
            fields["urls"] = json.dumps(list(fields["urls"]))
        if "tags" in fields and isinstance(fields["tags"], (list, tuple)):
            fields["tags"] = json.dumps(list(fields["tags"]))
        sets = ", ".join(f"{k}=?" for k in fields)
        vals = list(fields.values()) + [nid]
        with self.st.conn:
            self.st.conn.execute(f"update note set {sets} where id=?", vals)

    @dbcall
    def delete_note(self, nid: str) -> None:
        row = self.st.conn.execute("select id from note where id=?", (nid,)).fetchone()
        if not row:
            raise NotFound(f"note {nid!r} not found")
        with self.st.conn:
            self.st.conn.execute("delete from note where id=?", (nid,))

    @dbcall
    def list_notes(self, tag: str = "", query: str = "", limit: int = 50, status: str = "", kind: str = "", due: str = "") -> list[dict[str, Any]]:
        sql = "select * from note"
        clauses, args = [], []
        if tag:
            clauses.append("tags like ?")
            args.append(f'%"{tag}"%')
        if query:
            clauses.append("(title like ? or body like ?)")
            args.extend([f"%{query}%", f"%{query}%"])
        if status:
            clauses.append("status=?")
            args.append(status)
        else:
            clauses.append("status!='archived'")          # "all" hides what was archived
        if kind:
            clauses.append("kind=?")
            args.append(kind)
        if due:                                           # the notes meant to be started on or before this day and not finished
            clauses.append("do_on!='' and do_on<=? and status in ('open','in_progress')")
            args.append(due)
        if clauses:
            sql += " where " + " and ".join(clauses)
        sql += " order by pinned desc, created_at desc limit ?"
        args.append(limit)

        rows = self.st.conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["urls"] = json.loads(d["urls"] or "[]")
            d["tags"] = json.loads(d["tags"] or "[]")
            out.append(d)
        return out

    @dbcall
    def set_google_link(self, nid: str, google_task_id: str) -> None:
        self.update_note(nid, google_task_id=google_task_id)

    @dbcall
    def set_job_link(self, nid: str, job_id: str, kind: str) -> None:
        self.update_note(nid, linked_job_id=job_id, linked_job_kind=kind, status="in_progress", pending="")

    @dbcall
    def pending_for_session(self, session: str) -> dict[str, Any] | None:
        """The newest note of this chat that has an offered action still waiting for the user's answer."""
        if not session:
            return None
        row = self.st.conn.execute("select id from note where session=? and pending!='' order by created_at desc limit 1", (session,)).fetchone()
        return self.get_note(row["id"]) if row else None

    @dbcall
    def set_status(self, nid: str, status: str) -> None:
        if status not in STATUSES:
            raise Validation(f"status must be one of {STATUSES}")
        self.update_note(nid, status=status, done_at=_now() if status == "done" else "")

    @dbcall
    def set_session(self, nid: str, session: str) -> None:
        """The chat this note's work happens in; a note with a chat is in progress."""
        self.update_note(nid, session=session, status="in_progress", pending="")

    @dbcall
    def mark_done_for_job(self, job_id: str) -> int:
        """A job finished: every in-progress note that started it is done."""
        if not job_id:
            return 0
        now = _now()
        with self.st.conn:
            cur = self.st.conn.execute("update note set status='done', done_at=?, updated_at=? where linked_job_id=? and status='in_progress'", (now, now, job_id))
        return cur.rowcount

    @dbcall
    def counts(self, today: str = "") -> dict[str, int]:
        out = {s: 0 for s in STATUSES}
        for r in self.st.conn.execute("select status, count(*) n from note group by status"):
            out[r["status"]] = r["n"]
        day = today or datetime.date.today().isoformat()
        out["due"] = self.st.conn.execute("select count(*) from note where do_on!='' and do_on<=? and status in ('open','in_progress')", (day,)).fetchone()[0]
        return out

    @dbcall
    def reconcile(self) -> int:
        """In-progress notes whose job already finished (before the app marked them, or while it was down) become done."""
        now, n = _now(), 0
        for table, ok, kind in (("blog_post", "ready", "blog"), ("study_course", "done", "study")):
            try:
                with self.st.conn:
                    n += self.st.conn.execute(
                        f"update note set status='done', done_at=?, updated_at=? where status='in_progress' and linked_job_kind=? "  # noqa: S608 - fixed table names
                        f"and linked_job_id in (select id from {table} where status=?)", (now, now, kind, ok)).rowcount
            except Exception:  # noqa: BLE001 - the job table may not exist in this install
                continue
        return n
