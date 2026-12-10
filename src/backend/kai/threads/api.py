"""HTTP for the Threads page (PTR-27): capture, list, one thread with its timeline and mandate, lifecycle buttons, "Discuss in chat"."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from ..errors import Validation
from . import pursue as P
from .cards import thread_card
from .store import ThreadStore
from .tools import capture_text


class CaptureReq(BaseModel):
    text: str = Field(..., min_length=1, max_length=20000)
    title: str = Field("", max_length=200)
    pursue: bool = False


class PatchReq(BaseModel):
    title: str | None = Field(None, max_length=200)
    body: str | None = Field(None, max_length=20000)
    expected_rev: int | None = None


class StateReq(BaseModel):
    action: str
    resolution: str = ""
    note: str = ""
    expected_rev: int | None = None


class PursueReq(BaseModel):
    outcome: str = Field("", max_length=500)
    why: str = Field("", max_length=1000)
    autonomy: int = 2
    cadence: str = "weekly"
    due: str = ""
    done_when: list[dict] = Field(default_factory=list)
    first_moves: list[str] = Field(default_factory=list)


class AnswerReq(BaseModel):
    ask_id: int
    answer: str = Field(..., min_length=1, max_length=2000)


def make_thread_api(threads: ThreadStore, *, make_session=None, triager=None, proposals=None) -> APIRouter:
    router = APIRouter(prefix="/api/threads")

    def shaped(t: dict) -> dict:
        return thread_card(threads, t) | {"created_at": t["created_at"], "last_activity_at": t["last_activity_at"], "rev": t["rev"], "private": t["private"]}

    @router.get("")
    def list_threads(query: str = "", state: str = "", stage: str = "", include_resolved: bool = False, limit: int = 100):
        rows = threads.list(query=query, state=state or None, stage=stage or None, include_resolved=include_resolved or state == "resolved", limit=limit)
        out = [shaped(t) for t in rows]
        return {"threads": out, "counts": threads.counts() | {"needs_you": sum(1 for t in out if t["health"] in ("needs_you", "blocked", "locked"))}}

    @router.post("")
    def capture(req: CaptureReq):
        _, meta = capture_text(threads, req.text, title=req.title, pursue=req.pursue)
        if not meta:
            raise Validation("write something to keep")
        return shaped(threads.get(meta["thread"]))

    @router.get("/proposals/open")
    def open_proposals():
        return {"proposals": proposals.open() if proposals is not None else []}

    @router.post("/proposals/run")
    def run_proposals():
        return {"made": proposals.run() if proposals is not None else []}

    @router.post("/proposals/{pid}/{verb}")
    def decide(pid: int, verb: str):
        if proposals is None or verb not in ("accept", "decline"):
            raise Validation("accept or decline")
        return proposals.decide(pid, verb == "accept")

    @router.get("/{ref}")
    def detail(ref: str, limit: int = 200):
        t = threads.get(ref)
        ents = threads.entries(t["id"], limit=limit)
        return {"thread": shaped(t), "note": threads.note(t["id"]), "mandate": threads.mandate.get(t["id"]), "entries": ents,
                "conversations": threads.conversations(t["id"]), "chain": threads.verify(t["id"]), "cost": threads.cost(t["id"])}

    @router.patch("/{ref}")
    def patch(ref: str, req: PatchReq):
        t = threads.get(ref)
        if req.title is not None:
            threads.update(t["id"], title=req.title, expected_rev=req.expected_rev, origin="api")
        if req.body is not None:
            threads.update_note(t["id"], body=req.body, origin="api")
        return shaped(threads.get(t["id"]))

    @router.post("/{ref}/state")
    def state(ref: str, req: StateReq):
        t = threads.get(ref)
        kw = {"outcome": t["title"]} if req.action == "pursue" else {}
        threads.transition(t["id"], req.action, resolution=req.resolution, note=req.note, expected_rev=req.expected_rev, origin="button", **kw)
        return shaped(threads.get(t["id"]))

    @router.post("/{ref}/answer")
    def answer(ref: str, req: AnswerReq):
        t = threads.get(ref)
        P.answer_ask(threads, t["id"], req.ask_id, req.answer)
        return shaped(threads.get(t["id"]))

    @router.get("/{ref}/pursue-draft")
    def pursue_draft(ref: str):
        return P.draft(threads, ref)

    @router.post("/{ref}/pursue")
    def pursue(ref: str, req: PursueReq):
        P.apply(threads, ref, req.model_dump())
        return shaped(threads.get(ref))

    @router.post("/{ref}/propose-done")
    def propose_done(ref: str):
        P.propose_done(threads, ref)
        return shaped(threads.get(ref))

    @router.get("/{ref}/export")
    def export(ref: str, fmt: str = "markdown"):
        return threads.export(ref, fmt, origin="button")

    @router.delete("/{ref}/entries/{entry_id}")
    def erase_entry(ref: str, entry_id: int):
        threads.erase(ref, entry_id, origin="button")
        return {"ok": True}

    @router.post("/{ref}/undo")
    def undo(ref: str):
        if triager is None:
            raise Validation("undo is not available here")
        return {"message": triager.undo(ref), "thread": shaped(threads.get(ref))}

    @router.post("/{ref}/chat")
    def discuss(ref: str):
        """Open the thread's owner chat (the one it was captured in), or a new chat that becomes its owner."""
        t = threads.get(ref)
        owner = next((c for c in threads.conversations(t["id"], active_only=True) if c["role"] == "owner"), None)
        if owner is not None:
            return {"session_id": owner["session"], "created": False}
        if make_session is None:
            raise Validation("chat is not available here")
        sid = make_session(t["title"][:60])
        threads.bind(t["id"], sid, "owner", primary=True)
        threads.focus(t["id"], sid)
        return {"session_id": sid, "created": True}

    return router
