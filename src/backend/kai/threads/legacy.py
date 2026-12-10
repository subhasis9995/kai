"""The notes service as the rest of the app still calls it (PTR-22), with every write going through the ThreadStore.

The Notes page, the chat's note path, the Google Tasks sync and the job-finish hooks still hold a `NotesStore`. Handing them this wrapper instead means
a note they make is a thread, a job link or a status change is a timeline entry, and nothing writes a thread's note row behind the store's back.
Reads and every other call pass straight through. DELETE THIS FILE in PTR-51, when the Notes page and `/api/notes*` are removed."""
from __future__ import annotations

import logging

from ..errors import NotFound, Validation
from ..notes.store import NotesStore
from .store import ThreadStore

log = logging.getLogger("kai.threads.legacy")
_FIELDS_VIA_THREAD = ("body", "urls", "tags", "pinned", "kind", "do_on")


class LegacyNotes:
    def __init__(self, notes: NotesStore, threads: ThreadStore):
        self._raw, self._threads = notes, threads

    def __getattr__(self, name):          # reads and anything not overridden below
        return getattr(self._raw, name)

    def add_note(self, title: str, body: str = "", urls=None, tags=None, source: str = "chat", pinned: int = 0, session: str = "", pending: str = "",
                 kind: str = "", do_on: str = "", thread_id: str = "") -> str:
        if thread_id:
            return self._raw.add_note(title, body, urls, tags, source, pinned, session, pending, kind, do_on, thread_id)
        t = self._threads.create(title, body or "", urls=urls, tags=tags, source=source, pinned=bool(pinned), session=session, kind=kind, do_on=do_on)
        nid = t["facets"]["note"]
        if pending:
            self._threads.set_pending(t["id"], pending, f"Offered to start: {pending}", session=session)
            self._raw.update_note(nid, pending=pending)
        return nid

    def _tid(self, nid: str) -> str:
        return self._threads.thread_for_note(nid)

    def update_note(self, nid: str, **fields) -> None:
        tid = self._tid(nid)
        if not tid:
            return self._raw.update_note(nid, **fields)
        if "status" in fields:
            self.set_status(nid, fields.pop("status"))
            fields.pop("done_at", None)
        title = fields.pop("title", None)
        if title is not None:
            self._threads.update(tid, title=title)
        via = {k: fields.pop(k) for k in _FIELDS_VIA_THREAD if k in fields}
        if via:
            if "pinned" in via:
                via["pinned"] = bool(via["pinned"])
            self._threads.update_note(tid, **via)
        if "pending" in fields:                          # an offered action answered or cleared
            self._threads.set_pending(tid, fields.pop("pending"))
        if fields:                                       # session, google/job columns: facet bookkeeping
            self._raw.update_note(nid, **fields)
        return None

    def set_status(self, nid: str, status: str) -> None:
        tid = self._tid(nid)
        if not tid:
            return self._raw.set_status(nid, status)
        row = self._threads.get(tid)
        if status == "done":
            self._threads.transition(tid, "resolve", resolution="done", override=True)
        elif status == "archived":
            self._threads.transition(tid, "resolve", resolution="dropped")
        elif status in ("open", "in_progress"):
            if row["state"] == "resolved":
                self._threads.transition(tid, "reopen")
            elif row["state"] == "parked":
                self._threads.transition(tid, "unpark")
        else:
            raise Validation("status must be one of open, in_progress, done, archived")
        return None

    def set_job_link(self, nid: str, job_id: str, kind: str) -> None:
        tid = self._tid(nid)
        return self._threads.set_job_link(tid, job_id, kind) if tid else self._raw.set_job_link(nid, job_id, kind)

    def set_google_link(self, nid: str, google_task_id: str) -> None:
        tid = self._tid(nid)
        return self._threads.set_google_link(tid, google_task_id) if tid else self._raw.set_google_link(nid, google_task_id)

    def mark_done_for_job(self, job_id: str) -> int:
        """A job finished: the thread that started it is done (a thread that is still pursued with unproven criteria stays open)."""
        t = self._threads.find_by_job(job_id)
        if t is None or t["state"] != "open":
            return self._raw.mark_done_for_job(job_id)
        try:
            self._threads.transition(t["id"], "resolve", resolution="done", author="system", actor="system", origin="job")
        except Validation:
            log.info("%s stays open: its done-when is not proven yet", t["ref_label"])
            return 0
        return 1

    def delete_note(self, nid: str) -> None:
        tid = self._tid(nid)
        if not tid:
            return self._raw.delete_note(nid)
        try:
            self._threads.erase(tid)
            self._threads.transition(tid, "resolve", resolution="dropped")
        except NotFound:
            pass
        return None
