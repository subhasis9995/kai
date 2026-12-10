"""FastAPI endpoints for Notes & Tasks automation (NT-4 / PNT-07) and the notes hub: lifecycle, Start, counts, goal link (NT-5 / PNT-14, PNT-15)."""
from __future__ import annotations

import datetime
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..errors import NotFound, Validation
from ..google.tasks import sync_note_google
from .actions import start_note, trigger_note_action
from .store import NotesStore

log = logging.getLogger("kai.notes.api")


def _day(value: str) -> str:
    """A date the user typed for `do_on` as YYYY-MM-DD ('' clears it)."""
    if not value:
        return ""
    try:
        return datetime.date.fromisoformat(value[:10]).isoformat()
    except ValueError as e:
        raise Validation("do_on must be a date like 2026-12-31") from e


class CreateNoteReq(BaseModel):
    title: str = Field(..., max_length=200)
    body: str = Field("", max_length=50000)
    urls: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    pinned: int = Field(0)
    do_on: str = Field("", description="Day to start, YYYY-MM-DD")


class UpdateNoteReq(BaseModel):
    title: str | None = Field(None, max_length=200)
    body: str | None = Field(None, max_length=50000)
    urls: list[str] | None = None
    tags: list[str] | None = None
    pinned: int | None = None
    do_on: str | None = None


class PromoteReq(BaseModel):
    due: str = Field("", description="Due date string, e.g. '2026-10-20'")


class ActionReq(BaseModel):
    action: str = Field(..., description="'blog' | 'study'")


class StatusReq(BaseModel):
    status: str = Field(..., description="'open' | 'in_progress' | 'done' | 'archived'")


class GoalReq(BaseModel):
    goal_id: int | None = Field(None, description="Goal to attach the note to; null detaches it")


def make_notes_api(
    notes: NotesStore, todo=None, blog_service=None, study_service=None, google_tasks=None, make_session=None, work=None, chat=None, goals=None
) -> APIRouter:
    """`work` (the work board) adds the live state of a note's linked job; `make_session(title)` opens a chat for a note that has none;
    `chat` (the engine) lets Start post into a note's chat and run a turn there; `goals` links a note to a goal."""
    router = APIRouter(prefix="/api/notes")

    def goal_of(nid: str):
        if goals is None:
            return None
        try:
            row = goals.st.conn.execute(
                "select g.id, g.title from goal_link l join goal g on g.id = l.goal_id where l.kind='note' and l.ref=?", (nid,)
            ).fetchone()
        except Exception:  # noqa: BLE001 - a goals table that is not there yet is simply "no goal"
            return None
        return {"id": row["id"], "title": row["title"]} if row else None

    def shaped(note: dict) -> dict:
        """The note as the screens read it: Google sync state, its goal, and the live state of its job."""
        out = {**note, "sync": "synced" if note.get("google_task_id") else "local"}
        goal = goal_of(note["id"])
        if goal:
            out["goal"] = goal
        jid = note.get("linked_job_id")
        job = work.find_job(jid) if (work is not None and jid) else None
        if job:
            out["job"] = {k: job.get(k) for k in ("status", "step", "link", "source", "id")}
        return out

    def job_status(jid: str):
        job = work.find_job(jid) if work is not None else None
        return job["status"] if job else None

    @router.get("")
    async def list_notes(tag: str = "", query: str = "", status: str = "", kind: str = "", due: str = ""):
        day = datetime.date.today().isoformat() if due == "today" else due
        notes.reconcile()
        return {"notes": [shaped(n) for n in notes.list_notes(tag=tag, query=query, status=status, kind=kind, due=day)]}

    @router.get("/counts")
    async def counts():
        notes.reconcile()
        return notes.counts()

    @router.post("")
    async def create_note(req: CreateNoteReq):
        try:
            nid = notes.add_note(title=req.title, body=req.body, urls=req.urls, tags=req.tags, pinned=req.pinned, source="api", do_on=_day(req.do_on))
            return shaped(notes.get_note(nid))
        except Validation as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @router.get("/{nid}")
    async def get_note(nid: str):
        try:
            return shaped(notes.get_note(nid))
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note not found") from e

    @router.patch("/{nid}")
    async def update_note(nid: str, req: UpdateNoteReq):
        fields = {k: v for k, v in req.model_dump().items() if v is not None}
        if "do_on" in fields:
            fields["do_on"] = _day(fields["do_on"])
        try:
            notes.update_note(nid, **fields)
            return shaped(notes.get_note(nid))
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note not found") from e

    @router.delete("/{nid}")
    async def delete_note(nid: str):
        try:
            notes.delete_note(nid)
            return {"ok": True}
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note not found") from e

    @router.post("/{nid}/status")
    async def set_status(nid: str, req: StatusReq):
        try:
            notes.set_status(nid, req.status)
            return shaped(notes.get_note(nid))
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note not found") from e

    async def start_turn(sid: str, text: str):
        chat.turns.start(sid, text, None)       # creates the turn's task: it must run on the event loop, not on a worker thread

    @router.post("/{nid}/start")
    async def start(nid: str):
        """Start a pending note in its own chat (the one it was taken in, or a new one) and return that chat to open."""
        try:
            res = await start_note(
                notes, nid, blog_service=blog_service, study_service=study_service, make_session=make_session, job_status=job_status if work is not None else None,
                start_turn=start_turn if chat is not None and getattr(chat, "turns", None) is not None else None,
                announce=(lambda sid, text, meta: chat._final(sid, "text", text, meta=meta)) if chat is not None else None,  # noqa: SLF001
            )
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note not found") from e
        except Validation as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {**res, "note": shaped(res["note"])}

    @router.post("/{nid}/goal")
    async def set_goal(nid: str, req: GoalReq):
        if goals is None:
            raise HTTPException(status_code=400, detail="Goals are not available")
        try:
            notes.get_note(nid)
            current = goal_of(nid)
            if current:
                goals.unlink(current["id"], "note", nid)
            if req.goal_id is not None:
                goals.link(req.goal_id, "note", nid)
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note or goal not found") from e
        return shaped(notes.get_note(nid))

    @router.post("/{nid}/promote")
    async def promote_note(nid: str, req: PromoteReq):
        try:
            note = notes.get_note(nid)
            if todo is None:
                raise HTTPException(status_code=500, detail="To-do service not available")
            task = todo.add(title=note["title"], due=req.due or "", source="note")
            return {"ok": True, "message": f"Promoted note '{note['title']}' to task #{task['id']}", "task": task}
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note not found") from e

    @router.post("/{nid}/action")
    async def run_action(nid: str, req: ActionReq):
        try:
            msg = await trigger_note_action(
                notes_store=notes, note_id=nid, action=req.action, blog_service=blog_service, study_service=study_service,
                make_session=make_session, job_status=job_status if work is not None else None,
            )
            return {"ok": True, "message": msg, "note": shaped(notes.get_note(nid))}
        except NotFound as e:
            raise HTTPException(status_code=404, detail="Note not found") from e
        except Validation as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    @router.post("/sync")
    async def sync_notes():
        if google_tasks is None:
            raise HTTPException(status_code=400, detail="Google Tasks connector is not configured")
        summary = await sync_note_google(notes, google_tasks)
        return {"ok": True, "summary": summary}

    return router
