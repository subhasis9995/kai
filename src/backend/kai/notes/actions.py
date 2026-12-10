"""Action triggers: promotes notes into autonomous agent executions (NT-3 / PNT-04, PBW-14).

A promoted note starts a durable job with a chat of its own to be delivered to (the same `make_session` the study page uses), and a note
whose job is still running does not start a second one."""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from ..errors import Validation
from ..xcall import xcall
from .store import NotesStore

log = logging.getLogger("kai.notes.actions")
RUNNING = ("queued", "running", "waiting")


async def trigger_note_action(
    notes_store: NotesStore,
    note_id: str,
    action: str,
    blog_service: Any = None,
    study_service: Any = None,
    make_session: Callable | None = None,
    session: str = "",
    job_status: Callable[[str], str | None] | None = None,
) -> str:
    """Dispatches a note into a specialized agent pipeline ('blog' | 'study').
    `job_status(job id) -> work-board status or None` lets a note with a running job answer instead of starting another."""
    note = notes_store.get_note(note_id)
    action = (action or "").lower().strip()

    if action not in ("blog", "study"):
        raise Validation(f"Unknown action: {action}. Supported: 'blog', 'study'.")
    service = blog_service if action == "blog" else study_service
    if service is None:
        raise Validation("Technical blog service is not configured" if action == "blog" else "Study course service is not configured")

    linked = note.get("linked_job_id") or ""
    if linked and note.get("linked_job_kind") == action and job_status is not None and job_status(linked) in RUNNING:
        return f"A {action} job for '{note['title']}' is already running (job id: {linked}). Track it on the Work Board."

    topic = note["title"]
    if action == "blog":
        if note.get("body"):
            topic = note["body"] if note["body"].lower().startswith(topic.lower()) else f"{topic} — {note['body']}"
        session = session or note.get("session") or ""
        bid = await xcall(service.start, topic, session=session, new_chat=not session, sources=note.get("urls") or [])
        notes_store.set_job_link(note_id, bid, "blog")
        return f"🚀 Started technical blog on '{note['title']}' (job id: {bid}). Track progress on the Work Board."

    session = session or note.get("session") or None
    if session is None and make_session is not None:
        try:
            session = await xcall(make_session, f"Study: {note['title']}"[:80])
        except Exception:  # noqa: BLE001 - the course still runs; it is just not tied to a chat
            log.warning("could not create a chat for the study course", exc_info=True)
    res = await xcall(service.start, topic, session=session)
    cid = res.get("id") if isinstance(res, dict) else str(res)
    notes_store.set_job_link(note_id, cid, "study")
    return f"📚 Started study course on '{note['title']}' (job id: {cid}). View on the Study page."


async def start_note(
    notes_store: NotesStore,
    note_id: str,
    *,
    blog_service: Any = None,
    study_service: Any = None,
    make_session: Callable | None = None,
    start_turn: Callable | None = None,
    announce: Callable | None = None,
    job_status: Callable[[str], str | None] | None = None,
    seed_only: bool = False,
) -> dict:
    """Start a pending note: the work runs in the note's own chat (the one it was taken in, or a new one for a note made on the Notes page).
    blog / study start their pipeline there with the progress card; any other kind is posted as the first message of a normal turn, so the
    one brain picks the capability (stock review, code task, research...). Idempotent: a note whose job still runs just points at its chat."""
    note = notes_store.get_note(note_id)
    linked = note.get("linked_job_id") or ""
    if linked and job_status is not None and job_status(linked) in RUNNING and note.get("session"):
        return {"session": note["session"], "started": False, "message": f"Already running (job id: {linked}).", "note": note}
    session = note.get("session") or ""
    if not session:
        if make_session is None:
            raise Validation("Cannot open a chat for this note")
        session = await xcall(make_session, f"Note: {note['title']}"[:80])
    await xcall(notes_store.set_session, note_id, session)
    kind = note.get("kind") or "other"
    if kind in ("blog", "study"):
        text = await trigger_note_action(notes_store, note_id, kind, blog_service=blog_service, study_service=study_service, session=session, job_status=job_status)
        job = notes_store.get_note(note_id)["linked_job_id"]
        meta = {"note_id": note_id}
        if kind == "blog" and job:
            meta.update({"agent": "blog", "blog_post": job, "work": {"source": "blog", "id": job}})
        elif job:
            meta["study_course"] = job
        if announce is not None:
            await xcall(announce, session, text, meta)
    else:
        if start_turn is None and not seed_only:
            raise Validation("Cannot start this kind of note from here")
        links = "".join(f"{chr(10)}{u}" for u in note.get("urls") or [])
        body = f"{chr(10)}{note['body']}" if note.get("body") and note["body"] != note["title"] else ""
        text = f"Let's work on my note: {note['title']}{body}{links}"
        if not seed_only:
            await xcall(start_turn, session, text)
        return {"session": session, "started": True, "message": text, "seed": text, "note": notes_store.get_note(note_id)}
    return {"session": session, "started": True, "message": text, "note": notes_store.get_note(note_id)}


def completing(notes_store: NotesStore, deliver: Callable) -> Callable:
    """Wrap a job's `on_finish(row)` so the note that started the job is marked done when the job finishes successfully (blog `ready`,
    study course `done`); the delivery into the chat still runs first and its result is returned unchanged."""

    async def run(row: dict):
        try:
            return await xcall(deliver, row)
        finally:
            if row.get("status") in ("ready", "done"):
                try:
                    await xcall(notes_store.mark_done_for_job, str(row.get("id") or ""))
                except Exception:  # noqa: BLE001 - tracking must never break delivery
                    log.warning("could not mark the note done", exc_info=True)

    return run
