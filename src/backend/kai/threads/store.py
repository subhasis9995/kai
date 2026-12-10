"""ThreadStore (PTR-11, SPEC-threads THR-1..3, THR-7, THR-8): the one write path for threads.

- Create, read, list and update threads; every change is an entry on the thread's hash-chained timeline plus a metadata-only `audit` row.
- The lifecycle is a fixed state machine (THR-3). Invalid moves raise `Validation`; asking for the state a thread is already in is a no-op
  (no second entry), so a retried request is safe.
- `rev` guards the thread's own fields (title, stage, state, ...). A writer that read revision N and writes after someone else bumped it gets
  `Conflict` and re-reads. Appending an entry does not bump `rev`, so a chat capture never conflicts with a user's state change.
- A thread is addressed by its id (`th_...`), its short ref (`T-12`, `t12`, `12`)."""
from __future__ import annotations

import datetime
import json
import logging
import re
import secrets
from collections.abc import Callable

from ..automation.goals import LINK_KINDS, Goals
from ..errors import Conflict, NotFound, Validation
from ..notes.kinds import KINDS as NOTE_KINDS
from ..notes.store import NotesStore
from ..store import dbcall
from . import chain
from .mandate import Mandate
from .schema import AUTHORS, ENTRY_KINDS, RESOLUTIONS, STAGES, STATES, _has_column, _has_table, ensure_schema

log = logging.getLogger("kai.threads")
MAX_TITLE = 200
MAX_TEXT = 20_000
_REF = re.compile(r"^\s*t?-?\s*(\d+)\s*$", re.I)

# action -> (allowed from (stage, state) predicate description, handler key). The table is the spec's THR-3.
ACTIONS = ("shape", "pursue", "stop", "park", "unpark", "resolve", "reopen")
PENDING_ACTIONS = ("blog", "study", "stock", "research", "app")        # what Kai may offer to start from a capture (notes/tools.py OFFER)


def _ref_label(ref: int) -> str:
    return f"T-{ref}"


class ThreadStore:
    def __init__(self, store, audit=None, clock: Callable[[], str] = chain.now, *, notes: NotesStore | None = None, goals: Goals | None = None,
                 ledger=None):
        """`notes` and `goals` are the facet services (the `note` and `goal` tables). A thread's note facet holds the user's own text and the
        Google Tasks and job links; its goal facet (a pursued thread) holds the mandate. Only this class writes thread-linked facets.
        `ledger` (the usage ledger) is only read, for a thread's cost."""
        self.st, self.audit, self.clock, self.ledger = store, audit, clock, ledger
        self.notes = notes or NotesStore(store)
        self.goals = goals or Goals(store, audit=audit)
        ensure_schema(store)
        self.mandate = Mandate(self)

    # ---- addressing -------------------------------------------------------------------------------------------------------
    def _row(self, key):
        conn = self.st.conn
        if isinstance(key, int) or (isinstance(key, str) and _REF.match(key) and not key.startswith("th_")):
            n = key if isinstance(key, int) else int(_REF.match(key).group(1))
            row = conn.execute("select * from thread where ref=?", (n,)).fetchone()
        else:
            row = conn.execute("select * from thread where id=?", (str(key),)).fetchone()
        if row is None:
            raise NotFound(f"thread {key!r} not found")
        return row

    def _facets(self, tid: str) -> dict:
        conn, out = self.st.conn, {"note": None, "goal": None}
        for table in ("note", "goal"):
            if _has_table(conn, table) and _has_column(conn, table, "thread_id"):
                r = conn.execute(f"select id from {table} where thread_id=?", (tid,)).fetchone()
                out[table] = r["id"] if r else None
        return out

    def _dict(self, row, *, facets: bool = False) -> dict:
        d = dict(row)
        d["ref_label"] = _ref_label(d["ref"])
        d["private"] = bool(d["private"])
        if facets:
            d["facets"] = self._facets(d["id"])
        return d

    def _audit(self, actor: str, verb: str, row, **meta) -> None:
        if self.audit is not None:
            self.audit.record(actor, f"thread.{verb}", _ref_label(row["ref"]), meta=meta)

    # ---- create / read ----------------------------------------------------------------------------------------------------
    @dbcall
    def create(self, title: str, text: str = "", *, stage: str = "captured", author: str = "user", actor: str = "user", origin: str = "chat",
               session: str = "", message_id: int | None = None, refs: dict | None = None, private: bool = False, parent_id: str = "",
               ts: str | None = None, urls: list[str] | None = None, tags: list[str] | None = None, source: str = "chat", pinned: bool = False,
               kind: str = "", do_on: str = "") -> dict:
        title = (title or "").strip()
        if not title:
            raise Validation("a thread needs a title")
        if len(title) > MAX_TITLE or len(text or "") > MAX_TEXT:
            raise Validation(f"a title is at most {MAX_TITLE} characters and the text at most {MAX_TEXT}")
        if stage not in STAGES:
            raise Validation(f"stage must be one of {STAGES}")
        if author not in AUTHORS:
            raise Validation(f"author must be one of {AUTHORS}")
        conn, now = self.st.conn, ts or self.clock()
        tid = f"th_{secrets.token_hex(6)}"
        with conn:
            if parent_id:
                self._row(parent_id)
            ref = conn.execute("select coalesce(max(ref), 0) + 1 as n from thread").fetchone()["n"]
            conn.execute("insert into thread(id,ref,title,stage,state,private,parent_id,created_at,updated_at,last_activity_at) values(?,?,?,?,?,?,?,?,?,?)",
                         (tid, ref, title, stage, "open", 1 if private else 0, parent_id, now, now, now))
            chain.append(conn, tid, "capture", text.strip() or title, author=author, actor=actor, origin=origin, session=session,
                         message_id=message_id, refs=refs, ts=now)
            if session:
                self._set_primary(conn, session, tid)
                conn.execute("insert or ignore into thread_conversation(thread_id,session,role,since,is_primary) values(?,?,?,?,1)", (tid, session, "owner", now))
            self._check_note_fields(kind=kind or None, do_on=do_on or None)
            self.notes.add_note(title, body=(text or "").strip(), urls=urls, tags=tags, source=source, pinned=1 if pinned else 0, session=session,
                                kind=kind, do_on=do_on, thread_id=tid)
            row = self._row(tid)
        self._audit(actor, "create", row, stage=stage, origin=origin)
        return self._dict(row, facets=True)

    @dbcall
    def get(self, key) -> dict:
        return self._dict(self._row(key), facets=True)

    @dbcall
    def list(self, *, state: str | None = None, stage: str | None = None, query: str = "", include_resolved: bool = False,
             parent_id: str | None = None, limit: int = 50) -> list[dict]:
        sql, args = "select * from thread where 1=1", []
        if state:
            sql += " and state=?"
            args.append(state)
        elif not include_resolved:
            sql += " and state!='resolved'"
        if stage:
            sql += " and stage=?"
            args.append(stage)
        if parent_id is not None:
            sql += " and parent_id=?"
            args.append(parent_id)
        if query.strip():
            like = f"%{query.strip()}%"
            sql += " and (title like ? or exists(select 1 from thread_entry e where e.thread_id=thread.id and e.kind='capture' and e.text like ?))"
            args += [like, like]
        sql += " order by last_activity_at desc, ref desc limit ?"
        args.append(max(1, min(int(limit), 500)))
        return [self._dict(r) for r in self.st.conn.execute(sql, args).fetchall()]

    @dbcall
    def counts(self) -> dict:
        conn = self.st.conn
        by_state = {r["state"]: r["n"] for r in conn.execute("select state, count(*) n from thread group by state")}
        by_stage = {r["stage"]: r["n"] for r in conn.execute("select stage, count(*) n from thread where state!='resolved' group by stage")}
        return {"state": {s: by_state.get(s, 0) for s in STATES}, "stage": {s: by_stage.get(s, 0) for s in STAGES}}

    # ---- timeline -----------------------------------------------------------------------------------------------------------
    @dbcall
    def entries(self, key, *, kind: str | None = None, limit: int = 200, after_id: int = 0) -> list[dict]:
        row = self._row(key)
        sql, args = "select * from thread_entry where thread_id=? and id>?", [row["id"], int(after_id)]
        if kind:
            sql += " and kind=?"
            args.append(kind)
        out = []
        for r in self.st.conn.execute(sql + " order by id limit ?", (*args, max(1, min(int(limit), 1000)))).fetchall():
            d = dict(r)
            d["refs"] = json.loads(d["refs"] or "{}")
            d["undo"] = json.loads(d["undo"]) if d["undo"] else None
            out.append(d)
        return out

    @dbcall
    def add_entry(self, key, kind: str, text: str = "", *, author: str = "user", actor: str = "user", origin: str = "chat", session: str = "",
                  message_id: int | None = None, run_id: str = "", cid: str = "", refs: dict | None = None, cost: float = 0.0,
                  undo: dict | None = None, audit_action: str | None = None) -> dict:
        """Append one entry; the thread's `last_activity_at` moves, its `rev` does not."""
        if kind not in ENTRY_KINDS:
            raise Validation(f"entry kind must be one of {ENTRY_KINDS}")
        if author not in AUTHORS:
            raise Validation(f"author must be one of {AUTHORS}")
        if len(text or "") > MAX_TEXT:
            raise Validation(f"an entry is at most {MAX_TEXT} characters")
        conn = self.st.conn
        with conn:
            row = self._row(key)
            e = chain.append(conn, row["id"], kind, text, author=author, actor=actor, origin=origin, session=session, message_id=message_id,
                             run_id=run_id, cid=cid, refs=refs, cost=cost, undo=undo)
            conn.execute("update thread set last_activity_at=? where id=?", (e["ts"], row["id"]))
            if session:
                conn.execute("insert or ignore into thread_conversation(thread_id,session,role,since) values(?,?,?,?)", (row["id"], session, "mention", e["ts"]))
        if audit_action:
            self._audit(actor, audit_action, row, kind=kind, origin=origin)
        return e

    @dbcall
    def verify(self, key) -> dict:
        return chain.verify(self.st.conn, self._row(key)["id"])

    # ---- changes to the thread row ----------------------------------------------------------------------------------------
    def _check_rev(self, row, expected_rev: int | None) -> None:
        if expected_rev is not None and int(expected_rev) != row["rev"]:
            raise Conflict(f"{_ref_label(row['ref'])} changed (revision {row['rev']}, you had {expected_rev})", "Reload the thread and try again")

    @dbcall
    def update(self, key, *, title: str | None = None, private: bool | None = None, parent_id: str | None = None,
               expected_rev: int | None = None, author: str = "user", actor: str = "user", origin: str = "chat", session: str = "",
               message_id: int | None = None) -> dict:
        """Change the title, privacy or parent. Each changed field is recorded as an `edit` entry with its before and after."""
        conn = self.st.conn
        with conn:
            row = self._row(key)
            self._check_rev(row, expected_rev)
            changes: dict[str, tuple] = {}
            if title is not None and title.strip() != row["title"]:
                if not title.strip() or len(title.strip()) > MAX_TITLE:
                    raise Validation(f"a title is 1 to {MAX_TITLE} characters")
                changes["title"] = (row["title"], title.strip())
            if private is not None and int(bool(private)) != row["private"]:
                changes["private"] = (bool(row["private"]), bool(private))
            if parent_id is not None and parent_id != row["parent_id"]:
                if parent_id:
                    parent = self._row(parent_id)
                    if parent["id"] == row["id"] or self._is_ancestor(row["id"], parent["id"]):
                        raise Validation("a thread cannot be its own ancestor")
                    parent_id = parent["id"]
                changes["parent_id"] = (row["parent_id"], parent_id)
            if not changes:
                return self._dict(row, facets=True)
            now = self.clock()
            sets = {"title": changes.get("title", (0, row["title"]))[1], "private": int(changes["private"][1]) if "private" in changes else row["private"],
                    "parent_id": changes["parent_id"][1] if "parent_id" in changes else row["parent_id"]}
            conn.execute("update thread set title=?, private=?, parent_id=?, rev=rev+1, updated_at=?, last_activity_at=? where id=?",
                         (sets["title"], sets["private"], sets["parent_id"], now, now, row["id"]))
            if "title" in changes:
                conn.execute("update note set title=?, updated_at=? where thread_id=?", (changes["title"][1], now, row["id"]))
                conn.execute("update goal set title=?, updated_at=? where thread_id=?", (changes["title"][1][:120], now, row["id"]))
            for field, (old, new) in changes.items():
                chain.append(conn, row["id"], "edit", f"{field}: {old} -> {new}", author=author, actor=actor, origin=origin, session=session,
                             message_id=message_id, refs={"field": field, "before": old, "after": new}, undo={"set": {field: old}}, ts=now)
            new_row = self._row(row["id"])
        self._audit(actor, "edit", new_row, fields=",".join(changes))
        return self._dict(new_row, facets=True)

    def _is_ancestor(self, candidate: str, of: str) -> bool:
        seen, cur = set(), of
        while cur and cur not in seen:
            seen.add(cur)
            if cur == candidate:
                return True
            r = self.st.conn.execute("select parent_id from thread where id=?", (cur,)).fetchone()
            cur = r["parent_id"] if r else ""
        return False

    # ---- lifecycle (THR-3) ------------------------------------------------------------------------------------------------
    @dbcall
    def transition(self, key, action: str, *, resolution: str = "", note: str = "", outcome: str = "", expected_rev: int | None = None, author: str = "user",
                   actor: str = "user", origin: str = "chat", session: str = "", message_id: int | None = None, override: bool = False) -> dict:
        """Apply one lifecycle action: shape, pursue (`outcome` seeds the goal facet), stop, park, unpark, resolve (with `resolution`), reopen.
        Already being in the target state is a no-op. Anything else not allowed by the state machine raises `Validation`.
        A pursued thread is not resolved `done` while an evidence criterion has no reference, unless the user passes `override` (recorded)."""
        if action not in ACTIONS:
            raise Validation(f"action must be one of {ACTIONS}")
        if author not in AUTHORS:
            raise Validation(f"author must be one of {AUTHORS}")
        conn = self.st.conn
        with conn:
            row = self._row(key)
            self._check_rev(row, expected_rev)
            stage, state, res = row["stage"], row["state"], row["resolution"]
            new_stage, new_state, new_res = stage, state, res
            overridden: list[int] = []
            if action == "shape":
                if stage == "captured":
                    new_stage = "shaped"
                elif stage not in ("shaped", "pursued"):
                    raise Validation("only a captured thread can be shaped")
            elif action == "pursue":
                if state == "resolved":
                    raise Validation("reopen the thread before pursuing it")
                if stage in ("captured", "shaped"):
                    new_stage = "pursued"
            elif action == "stop":
                if stage == "pursued":
                    new_stage = "shaped"
                elif stage == "captured":
                    raise Validation("this thread is not being pursued")
            elif action == "park":
                if state == "resolved":
                    raise Validation("a resolved thread cannot be parked; reopen it first")
                new_state = "parked"
            elif action == "unpark":
                if state == "resolved":
                    raise Validation("a resolved thread is reopened, not unparked")
                new_state = "open"
            elif action == "resolve":
                if resolution not in RESOLUTIONS or not resolution:
                    raise Validation("resolve needs a resolution: done, kept or dropped")
                new_state, new_res = "resolved", resolution
                if resolution == "done" and stage == "pursued":
                    unproven = self.mandate.blockers_to_done(row)
                    if unproven and not (override and actor == "user"):
                        raise Validation("not proven yet: " + "; ".join(c["text"] for c in unproven) + ". Add the evidence, or resolve it yourself with an override")
                    overridden = [c["id"] for c in unproven]
            elif action == "reopen":
                if state != "resolved":
                    if state == "open":
                        return self._dict(row, facets=True)
                    raise Validation("only a resolved thread is reopened; use unpark for a parked one")
                new_state, new_res = "open", ""
            if (new_stage, new_state, new_res) == (stage, state, res):
                return self._dict(row, facets=True)           # idempotent: a retried request writes nothing
            now = self.clock()
            conn.execute("update thread set stage=?, state=?, resolution=?, resolved_at=?, rev=rev+1, updated_at=?, last_activity_at=? where id=?",
                         (new_stage, new_state, new_res, now if new_state == "resolved" else "", now, now, row["id"]))
            detail = f"{action}: {stage}/{state}{'/' + res if res else ''} -> {new_stage}/{new_state}{'/' + new_res if new_res else ''}"
            chain.append(conn, row["id"], "state", f"{detail}\n{note}".strip(), author=author, actor=actor, origin=origin, session=session,
                         message_id=message_id, refs={"action": action, "from": [stage, state, res], "to": [new_stage, new_state, new_res],
                                                      **({"override": overridden} if overridden else {})},
                         undo={"restore": {"stage": stage, "state": state, "resolution": res}}, ts=now)
            new_row = self._row(row["id"])
            if new_stage == "pursued":
                self._ensure_goal(new_row, outcome)
            self._sync_facets(conn, new_row)
        self._audit(actor, "state", new_row, action=action, to=f"{new_stage}/{new_state}")
        return self._dict(new_row, facets=True)

    # ---- facets (THR-2, THR-8) --------------------------------------------------------------------------------------------
    @staticmethod
    def _want_note_status(row, note) -> str:
        if row["state"] == "resolved":
            return "done" if row["resolution"] == "done" else "archived"
        return "in_progress" if note["linked_job_id"] else "open"

    @staticmethod
    def _want_goal_status(row) -> str:
        if row["state"] == "resolved":
            return "completed" if row["resolution"] == "done" else "archived"
        return "active" if row["stage"] == "pursued" and row["state"] == "open" else "paused"

    def _sync_facets(self, conn, row) -> None:
        """Map the thread's state onto the old status words of its note and goal rows (inside the caller's transaction)."""
        now = self.clock()
        note = conn.execute("select id, status, linked_job_id from note where thread_id=?", (row["id"],)).fetchone()
        if note is not None:
            want = self._want_note_status(row, note)
            if want != note["status"]:
                conn.execute("update note set status=?, done_at=?, updated_at=? where id=?", (want, now if want == "done" else "", now, note["id"]))
        goal = conn.execute("select id, status from goal where thread_id=?", (row["id"],)).fetchone()
        if goal is not None:
            want = self._want_goal_status(row)
            if want != goal["status"]:
                conn.execute("update goal set status=?, updated_at=? where id=?", (want, now, goal["id"]))

    def _ensure_goal(self, row, outcome: str = "") -> None:
        if self.st.conn.execute("select 1 from goal where thread_id=?", (row["id"],)).fetchone() is None:
            self.goals.create(row["title"][:120], outcome=outcome[:500], thread_id=row["id"])

    def _check_note_fields(self, *, urls=None, tags=None, kind=None, do_on=None, body=None, pinned=None) -> None:
        if urls is not None and not (isinstance(urls, list) and all(isinstance(u, str) for u in urls)):
            raise Validation("urls must be a list of strings")
        if tags is not None and not (isinstance(tags, list) and all(isinstance(t, str) for t in tags)):
            raise Validation("tags must be a list of strings")
        if kind is not None and kind not in NOTE_KINDS:
            raise Validation(f"kind must be one of {NOTE_KINDS}")
        if do_on:
            try:
                datetime.date.fromisoformat(do_on)
            except ValueError as e:
                raise Validation("do_on must be a date like 2026-12-31") from e
        if body is not None and len(body) > MAX_TEXT:
            raise Validation(f"the text is at most {MAX_TEXT} characters")

    def _note_id(self, row) -> str:
        r = self.st.conn.execute("select id from note where thread_id=?", (row["id"],)).fetchone()
        if r is None:
            raise NotFound(f"{_ref_label(row['ref'])} has no note facet")
        return r["id"]

    @dbcall
    def note(self, key) -> dict:
        """The thread's note facet: the user's body, urls, tags, kind, do_on, the Google Tasks link and the job link."""
        return self.notes.get_note(self._note_id(self._row(key)))

    @dbcall
    def update_note(self, key, *, body: str | None = None, urls: list[str] | None = None, tags: list[str] | None = None,
                    pinned: bool | None = None, kind: str | None = None, do_on: str | None = None, author: str = "user", actor: str = "user",
                    origin: str = "chat", session: str = "", message_id: int | None = None) -> dict:
        """Edit the user's own text and metadata. Each changed field is an `edit` entry with how to undo it; long text is not copied into refs."""
        self._check_note_fields(urls=urls, tags=tags, kind=kind, do_on=do_on, body=body)
        conn = self.st.conn
        with conn:
            row = self._row(key)
            nid = self._note_id(row)
            cur = self.notes.get_note(nid)
            want = {"body": body, "urls": urls, "tags": tags, "pinned": None if pinned is None else int(bool(pinned)), "kind": kind, "do_on": do_on}
            changed = {f: v for f, v in want.items() if v is not None and v != cur[f]}
            if not changed:
                return cur
            self.notes.update_note(nid, **changed)
            for field, new in changed.items():
                refs = {"field": field, "before_len": len(cur[field]), "after_len": len(new)} if field == "body" else {"field": field, "before": cur[field], "after": new}
                chain.append(conn, row["id"], "edit", f"{field} changed", author=author, actor=actor, origin=origin, session=session, message_id=message_id,
                             refs=refs, undo={"set": {field: cur[field]}})
            conn.execute("update thread set last_activity_at=? where id=?", (self.clock(), row["id"]))
        self._audit(actor, "edit", row, fields=",".join(changed))
        return self.notes.get_note(nid)

    @dbcall
    def set_job_link(self, key, job_id: str, job_kind: str, *, author: str = "system", actor: str = "user", origin: str = "chat", session: str = "") -> None:
        """A blog, study, research or other job was started from this thread: the note reads in progress and any offer waiting on a yes is cleared."""
        conn = self.st.conn
        with conn:
            row = self._row(key)
            self.notes.set_job_link(self._note_id(row), job_id, job_kind)
            conn.execute("update thread set pending='' where id=?", (row["id"],))
            e = chain.append(conn, row["id"], "link", f"started {job_kind} job {job_id}", author=author, actor=actor, origin=origin, session=session,
                             refs={"job": job_id, "job_kind": job_kind})
            conn.execute("update thread set last_activity_at=? where id=?", (e["ts"], row["id"]))
            self._sync_facets(conn, self._row(row["id"]))
        self._audit(actor, "link", row, job_kind=job_kind)

    @dbcall
    def set_google_link(self, key, google_task_id: str, *, author: str = "system", actor: str = "user", origin: str = "api", session: str = "") -> None:
        conn = self.st.conn
        with conn:
            row = self._row(key)
            self.notes.set_google_link(self._note_id(row), google_task_id)
            e = chain.append(conn, row["id"], "link", "linked to Google Tasks", author=author, actor=actor, origin=origin, session=session,
                             refs={"google_task": google_task_id})
            conn.execute("update thread set last_activity_at=? where id=?", (e["ts"], row["id"]))
        self._audit(actor, "link", row, target="google")

    @dbcall
    def check_facets(self, *, fix: bool = False) -> list[dict]:
        """Compare every thread with its note and goal rows. -> the drift found (`missing` facet, or a `status` that does not match the state);
        with `fix=True` the facets are repaired and the same list is returned."""
        conn, out = self.st.conn, []
        for row in conn.execute("select * from thread order by ref").fetchall():
            label = _ref_label(row["ref"])
            note = conn.execute("select id, status, linked_job_id from note where thread_id=?", (row["id"],)).fetchone()
            goal = conn.execute("select id, status from goal where thread_id=?", (row["id"],)).fetchone()
            if note is None:
                out.append({"ref": label, "facet": "note", "field": "missing", "have": None, "want": "a note row"})
            elif note["status"] != self._want_note_status(row, note):
                out.append({"ref": label, "facet": "note", "field": "status", "have": note["status"], "want": self._want_note_status(row, note)})
            if goal is None and row["stage"] == "pursued":
                out.append({"ref": label, "facet": "goal", "field": "missing", "have": None, "want": "a goal row"})
            elif goal is not None and goal["status"] != self._want_goal_status(row):
                out.append({"ref": label, "facet": "goal", "field": "status", "have": goal["status"], "want": self._want_goal_status(row)})
            if fix and any(d["ref"] == label for d in out):
                with conn:
                    if note is None:
                        first = conn.execute("select text from thread_entry where thread_id=? and kind='capture' order by id limit 1", (row["id"],)).fetchone()
                        body = first["text"] if first and first["text"] != row["title"] else ""
                        self.notes.add_note(row["title"], body=body, session="", thread_id=row["id"])
                    if row["stage"] == "pursued":
                        self._ensure_goal(row)
                    self._sync_facets(conn, row)
        return out

    # ---- offers, links, merge, lookups (THR-4, THR-5) ---------------------------------------------------------------------------
    @dbcall
    def set_pending(self, key, action: str, text: str = "", *, actor: str = "kai", origin: str = "chat", session: str = "") -> None:
        """An action Kai offered (`blog`, `study`, ...) and waits for a yes or no on; it survives a restart. An empty `action` clears it quietly."""
        if action and action not in PENDING_ACTIONS:
            raise Validation(f"an offered action is one of {PENDING_ACTIONS}")
        conn = self.st.conn
        with conn:
            row = self._row(key)
            if not action and not row["pending"]:
                return
            conn.execute("update thread set pending=? where id=?", (action, row["id"]))
            conn.execute("update note set pending=? where thread_id=?", (action, row["id"]))      # the chat's yes/no lookup reads the note facet
            if action:
                e = chain.append(conn, row["id"], "offer", text or f"offered: {action}", author="kai", actor=actor, origin=origin, session=session,
                                 refs={"action": action}, ts=self.clock())
                conn.execute("update thread set last_activity_at=? where id=?", (e["ts"], row["id"]))

    @dbcall
    def link(self, key, kind: str, ref: str, *, rel: str = "about", author: str = "user", actor: str = "user", origin: str = "chat", session: str = "") -> dict:
        """Link a thread to something: another thread, a task, a watch, an idea, a routine, a document or a note. Always a timeline entry; a pursued
        thread's goal facet also gets the `goal_link` row the goal tracker reads. Linking the same thing twice does nothing."""
        if kind not in LINK_KINDS + ("thread",):
            raise Validation(f"link kind must be one of {LINK_KINDS + ('thread',)}")
        ref = str(ref or "").strip()
        if not ref:
            raise Validation("a link needs a reference")
        conn = self.st.conn
        with conn:
            row = self._row(key)
            if kind == "thread":
                other = self._row(ref)
                if other["id"] == row["id"]:
                    raise Validation("a thread cannot link to itself")
                ref = _ref_label(other["ref"])
            refs = {"kind": kind, "ref": ref, "rel": rel}
            same = json.dumps(refs, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            if not conn.execute("select 1 from thread_entry where thread_id=? and kind='link' and refs=?", (row["id"], same)).fetchone():
                e = chain.append(conn, row["id"], "link", f"linked {kind} {ref}", author=author, actor=actor, origin=origin, session=session, refs=refs,
                                 undo={"unlink": {"kind": kind, "ref": ref}}, ts=self.clock())
                conn.execute("update thread set last_activity_at=? where id=?", (e["ts"], row["id"]))
            goal = conn.execute("select id from goal where thread_id=?", (row["id"],)).fetchone()
            if goal is not None and kind in LINK_KINDS:
                self.goals.link(goal["id"], kind, ref)
        self._audit(actor, "link", row, kind=kind)
        return refs

    @dbcall
    def merge(self, source, into, *, author: str = "user", actor: str = "user", origin: str = "chat", session: str = "") -> dict:
        """Fold `source` into `into`: its text, links and tags move to the target, the source is closed as dropped and keeps its own history
        (append-only), and both timelines say what happened. Undo is reopening the source."""
        conn = self.st.conn
        with conn:
            src, dst = self._row(source), self._row(into)
            if src["id"] == dst["id"]:
                raise Validation("a thread cannot be merged into itself")
            if src["state"] == "resolved" or dst["state"] == "resolved":
                raise Validation("only open or parked threads can be merged; reopen them first")
            s_note, d_note = self.note(src["id"]), self.note(dst["id"])
            body = d_note["body"]
            if s_note["body"].strip():
                body = (body + "\n\n" if body else "") + f"— merged from {_ref_label(src['ref'])} \"{src['title']}\" —\n{s_note['body']}"
            if len(body) > MAX_TEXT:
                raise Validation(f"the merged text would be over {MAX_TEXT} characters")
            ctx = {"author": author, "actor": actor, "origin": origin, "session": session}
            self.update_note(dst["id"], body=body, urls=list(dict.fromkeys(d_note["urls"] + s_note["urls"])),
                             tags=list(dict.fromkeys(d_note["tags"] + s_note["tags"])), **ctx)
            now = self.clock()
            for row, refs, text in ((dst, {"merged_from": _ref_label(src["ref"])}, f"merged in {_ref_label(src['ref'])} {src['title']}"),
                                    (src, {"merged_into": _ref_label(dst["ref"])}, f"merged into {_ref_label(dst['ref'])}")):
                e = chain.append(conn, row["id"], "link", text, ts=now, refs=refs, **ctx)
                conn.execute("update thread set last_activity_at=? where id=?", (e["ts"], row["id"]))
            self.transition(src["id"], "resolve", resolution="dropped", note=f"merged into {_ref_label(dst['ref'])}", **ctx)
        self._audit(actor, "merge", src, into=_ref_label(dst["ref"]))
        return {"source": _ref_label(src["ref"]), "into": _ref_label(dst["ref"])}

    @dbcall
    def find_by_job(self, job_id: str) -> dict | None:
        """The thread whose note started this job, if any."""
        if not job_id:
            return None
        r = self.st.conn.execute("select thread_id from note where linked_job_id=? and thread_id!='' limit 1", (job_id,)).fetchone()
        return self.get(r["thread_id"]) if r else None

    @dbcall
    def thread_for_note(self, note_id: str) -> str:
        r = self.st.conn.execute("select thread_id from note where id=?", (note_id,)).fetchone()
        return r["thread_id"] if r else ""

    # ---- erase, export, cost (THR-7) ----------------------------------------------------------------------------------------
    @dbcall
    def erase(self, key, entry_id: int | None = None, *, author: str = "user", actor: str = "user", origin: str = "button", session: str = "") -> dict:
        """Erase the user's text: one entry, or (no `entry_id`) the whole thread. Only the user may; the text becomes a tombstone, the chain
        stays valid, and a new `erased` entry records that it happened (never what was erased). A thread erase also blanks its note and goal facets
        and its title. Short field values kept in `refs` of earlier edit entries (a title or tag before/after) are part of the hash and stay."""
        if actor != "user" or author != "user":
            raise Validation("only the user can erase a thread's content")
        conn = self.st.conn
        with conn:
            row = self._row(key)
            if entry_id is not None:
                e = conn.execute("select id, kind, text from thread_entry where id=? and thread_id=?", (int(entry_id), row["id"])).fetchone()
                if e is None:
                    raise NotFound(f"entry {entry_id} is not in {_ref_label(row['ref'])}")
                ids = [e["id"]] if e["kind"] != "erased" and e["text"] != chain.ERASED else []
                refs, blank_facets = {"entry": e["id"]}, False
            else:
                ids = [r["id"] for r in conn.execute("select id from thread_entry where thread_id=? and kind!='erased' and text!=?", (row["id"], chain.ERASED))]
                refs, blank_facets = {"scope": "thread", "entries": len(ids)}, row["title"] != chain.ERASED
            if not ids and not blank_facets:
                return {"erased": 0, "ref": _ref_label(row["ref"])}
            now = self.clock()
            for i in ids:
                conn.execute("update thread_entry set text=? where id=?", (chain.ERASED, i))
            if blank_facets:
                conn.execute("update thread set title=?, rev=rev+1, updated_at=? where id=?", (chain.ERASED, now, row["id"]))
                conn.execute("update note set title=?, body='', urls='[]', tags='[]', updated_at=? where thread_id=?", (chain.ERASED, now, row["id"]))
                if _has_table(conn, "goal"):
                    conn.execute("update goal set title=?, outcome='', updated_at=? where thread_id=?", (chain.ERASED, now, row["id"]))
            e = chain.append(conn, row["id"], "erased", f"erased {len(ids)} entr{'y' if len(ids) == 1 else 'ies'}", author=author, actor=actor,
                             origin=origin, session=session, refs=refs, ts=now)
            conn.execute("update thread set last_activity_at=? where id=?", (e["ts"], row["id"]))
        self._audit(actor, "erase", row, scope="entry" if entry_id is not None else "thread", entries=len(ids), origin=origin)
        return {"erased": len(ids), "ref": _ref_label(row["ref"])}

    @dbcall
    def export(self, key, fmt: str = "json", *, actor: str = "user", origin: str = "button") -> dict:
        """The whole timeline with its chain, as JSON or Markdown -> {format, filename, content}. User-triggered and audited (count only)."""
        if fmt not in ("json", "markdown"):
            raise Validation("format must be json or markdown")
        conn = self.st.conn
        row = self._row(key)
        entries = []
        for r in conn.execute("select * from thread_entry where thread_id=? order by id", (row["id"],)).fetchall():
            d = dict(r)
            d["refs"] = json.loads(d["refs"] or "{}")
            d["undo"] = json.loads(d["undo"]) if d["undo"] else None
            entries.append(d)
        thread, check = self._dict(row, facets=True), chain.verify(conn, row["id"])
        note = self.note(row["id"]) if thread["facets"]["note"] else None
        slug = re.sub(r"[^a-z0-9]+", "-", row["title"].lower()).strip("-")[:40]
        stem = f"{_ref_label(row['ref'])}-{slug}" if slug else _ref_label(row["ref"])
        if fmt == "json":
            doc = {"exported_at": self.clock(), "thread": thread, "note": note, "entries": entries, "chain": check, "conversations": self.conversations(row["id"])}
            content, filename = json.dumps(doc, indent=2, ensure_ascii=False, default=str), f"{stem}.json"
        else:
            lines = [f"# {_ref_label(row['ref'])} {row['title']}", "",
                     f"Stage: {row['stage']} · State: {row['state']}" + (f" · Resolution: {row['resolution']}" if row["resolution"] else "")
                     + f" · Created: {row['created_at']}", ""]
            if note and note["body"]:
                lines += ["## Note", "", note["body"], ""]
            lines += ["## Timeline", ""]
            for e in entries:
                lines.append(f"- **{e['kind']}** · {e['author']} ({e['origin']}) · {e['ts']}" + (f" — {e['text']}" if e["text"] else ""))
            lines += ["", f"Chain: verified, {check['entries']} entries" if check["ok"] else f"Chain: BROKEN at entry {check['broken_at']} ({check['reason']})", ""]
            content, filename = "\n".join(lines), f"{stem}.md"
        self._audit(actor, "export", row, format=fmt, entries=len(entries), origin=origin)
        return {"format": fmt, "filename": filename, "content": content}

    @dbcall
    def cost(self, key, days: int | None = 7) -> dict:
        """Tokens and cost the usage ledger recorded for this thread (zeros when there is no ledger)."""
        row = self._row(key)
        if self.ledger is None:
            return {"ref": _ref_label(row["ref"]), "ext_tokens": 0, "local_tokens": 0, "cost_usd": 0.0, "calls": 0}
        return self.ledger.by_thread(_ref_label(row["ref"]), days)

    # ---- conversations (THR-4) --------------------------------------------------------------------------------------------
    @dbcall
    def bind(self, key, session: str, role: str = "focus", *, primary: bool = False) -> None:
        if role not in ("owner", "focus", "mention", "run"):
            raise Validation("role must be owner, focus, mention or run")
        if not session:
            raise Validation("a conversation needs a session id")
        conn = self.st.conn
        with conn:
            row = self._row(key)
            if role == "owner" and conn.execute("select 1 from thread_conversation where thread_id=? and role='owner' and session!=?", (row["id"], session)).fetchone():
                raise Validation("this thread already has an owner conversation")
            if primary:
                self._set_primary(conn, session, row["id"])
            conn.execute("insert into thread_conversation(thread_id,session,role,since,is_primary) values(?,?,?,?,?) "
                         "on conflict(thread_id,session,role) do update set is_primary=excluded.is_primary, until=''",
                         (row["id"], session, role, self.clock(), 1 if primary else 0))

    @staticmethod
    def _set_primary(conn, session: str, thread_id: str) -> None:
        """A chat has at most one primary thread: the one a plain message is about (THR-4)."""
        conn.execute("update thread_conversation set is_primary=0 where session=? and thread_id!=?", (session, thread_id))

    MAX_SECONDARY = 3

    @dbcall
    def focus(self, key, session: str) -> list[dict]:
        """Make `key` this chat's primary thread. At most three others stay in focus (the oldest focus drops, an owned thread never does).
        The result is mirrored into the chat's working memory as `threads: {primary, secondary}` (only through `patch_session_state`)."""
        if not session:
            raise Validation("a conversation needs a session id")
        conn = self.st.conn
        row = self._row(key)
        if conn.execute("select 1 from thread_conversation where thread_id=? and session=? and until=''", (row["id"], session)).fetchone():
            with conn:       # already in this chat (owner, mention, focus): it just becomes the primary
                self._set_primary(conn, session, row["id"])
                conn.execute("update thread_conversation set is_primary=1 where thread_id=? and session=? and until='' and role=(select role from thread_conversation "
                             "where thread_id=? and session=? and until='' order by role='owner' desc, since limit 1)", (row["id"], session, row["id"], session))
        else:
            self.bind(row["id"], session, "focus", primary=True)
        with conn:
            others = conn.execute("select thread_id, role from thread_conversation where session=? and until='' and is_primary=0 order by since", (session,)).fetchall()
            extra = [o for o in others if o["role"] in ("focus", "mention")]
            for o in extra[: max(0, len(others) - self.MAX_SECONDARY)]:
                conn.execute("update thread_conversation set until=? where thread_id=? and session=? and role=? and until=''", (self.clock(), o["thread_id"], session, o["role"]))
        return self._mirror_focus(session)

    @dbcall
    def clear_primary(self, session: str) -> None:
        """"New thread": nothing is the focus until the next capture."""
        with self.st.conn:
            self.st.conn.execute("update thread_conversation set is_primary=0 where session=?", (session,))
        self._mirror_focus(session)

    def _mirror_focus(self, session: str) -> list[dict]:
        held = self.threads_of_session(session)
        patch = getattr(self.st, "patch_session_state", None)
        if patch is not None:
            try:
                patch(session, {"threads": {"primary": next((h["ref_label"] for h in held if h["conv_primary"]), ""),
                                            "secondary": [h["ref_label"] for h in held if not h["conv_primary"]][: self.MAX_SECONDARY]}})
            except Exception:  # noqa: BLE001 - the mirror is a convenience; the bindings are the truth
                log.debug("focus mirror failed", exc_info=True)
        return held

    @dbcall
    def unbind(self, key, session: str, role: str | None = None) -> None:
        conn = self.st.conn
        with conn:
            row = self._row(key)
            sql, args = "update thread_conversation set until=?, is_primary=0 where thread_id=? and session=? and until=''", [self.clock(), row["id"], session]
            if role:
                sql += " and role=?"
                args.append(role)
            conn.execute(sql, args)

    @dbcall
    def conversations(self, key, *, active_only: bool = False) -> list[dict]:
        row = self._row(key)
        sql = "select * from thread_conversation where thread_id=?" + (" and until=''" if active_only else "") + " order by is_primary desc, since"
        return [dict(r) | {"is_primary": bool(r["is_primary"])} for r in self.st.conn.execute(sql, (row["id"],)).fetchall()]

    @dbcall
    def threads_of_session(self, session: str, *, active_only: bool = True) -> list[dict]:
        """The threads a chat holds (THR-4 multi-thread focus), primary first."""
        sql = ("select t.*, c.role as conv_role, c.is_primary as conv_primary from thread_conversation c join thread t on t.id=c.thread_id "
               "where c.session=?" + (" and c.until=''" if active_only else "") + " order by c.is_primary desc, c.since")
        return [self._dict(r) | {"conv_role": r["conv_role"], "conv_primary": bool(r["conv_primary"])} for r in self.st.conn.execute(sql, (session,)).fetchall()]
