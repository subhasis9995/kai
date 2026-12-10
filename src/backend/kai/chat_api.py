"""JSON + NDJSON streaming API for the chat UI."""
import json
import logging

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from . import aio
from .api_util import A
from .documents import ocr, parsing
from .output_api import validate_folder
from .turn_runner import TurnRunner

log = logging.getLogger("kai.chat_api")


class NewSession(BaseModel):
    title: str | None = None


class Rename(BaseModel):
    title: str


class Start(BaseModel):
    path: str | None = None


class FileSettings(BaseModel):
    docling_enabled: bool


class Relayout(BaseModel):
    as_: str | None = Field(default=None, alias="as")


class Send(BaseModel):
    text: str
    client_id: str | None = None


async def _snapshot(store, tid):
    t = await store.a.get_task(tid)
    if not t:
        return None
    rp = await store.a.resume_point(tid)
    appr = await store.atx(lambda c: c.execute(
        "select id,kind from approval where status='pending' and kind='action' and ref like ?", (f"task:{tid}:%",)).fetchone())
    return {"id": tid, "status": t["status"], "approval": dict(appr) if appr else None, "message": t["message"], "result": t["result"],
            "cloud_tokens": t["cloud_tokens"], "done_steps": rp["next_step"], "total_steps": len(rp["plan"])}


def make_chat_api(store, chat) -> APIRouter:
    r = APIRouter(prefix="/api/chat")

    async def title_of(sid):
        return ((await store.a.get_session(sid)) or {}).get("title") or "chat"

    runner = TurnRunner(chat, getattr(chat, "event_bus", None), title_of)
    chat.turns = runner   # the engine and the activity view ask it what is running

    async def need_session(sid):
        s = await store.a.get_session(sid)
        if not s or s["archived"]:
            raise HTTPException(404, "session not found")
        return s

    async def is_running(sid):
        if runner.running(sid):
            return True
        active = getattr(chat, "has_active_runs", None)   # a /browse or agent run the chat started keeps going after the turn ends
        if active and await active(sid):
            return True
        board = getattr(chat, "work", None)               # PW-03: a stock review, delegate job... started from this chat
        return bool(board and await aio.run_blocking(board.active_for_session, sid))

    @r.get("/sessions")
    async def list_sessions():
        sessions = await store.a.list_sessions()
        for s in sessions:
            s["running"] = await is_running(s["id"])
            s["unread"] = bool(s.get("unread"))
        return {"sessions": sessions}

    @r.post("/sessions", status_code=200)
    async def new_session(body: NewSession | None = None):
        return {"id": await store.a.create_session(body.title if body and body.title else "New chat")}

    @r.patch("/sessions/{sid}")
    async def rename(sid: str, body: Rename):
        await need_session(sid)
        await store.a.rename_session(sid, body.title)
        return await store.a.get_session(sid)

    @r.delete("/sessions/{sid}", status_code=204)
    async def archive(sid: str):
        await need_session(sid)
        await store.a.archive_session(sid)

    @r.get("/sessions/{sid}/messages")
    async def messages(sid: str, after: int = 0):
        sess = await need_session(sid)
        await A(chat).sync_notices(sid)
        if sess.get("unread") and not runner.running(sid):
            await store.a.set_session_unread(sid, False)
        allmsgs = await store.a.get_chat(sid)
        tasks = {}
        for m in allmsgs:
            if m["task_id"] and str(m["task_id"]) not in tasks:
                snap = await _snapshot(store, m["task_id"])
                if snap:
                    tasks[str(m["task_id"])] = snap
        return {"session": sess, "messages": [m for m in allmsgs if m["id"] > after], "tasks": tasks}

    @r.post("/sessions/{sid}/messages")
    async def send(sid: str, body: Send):
        await need_session(sid)
        if not body.text.strip():
            raise HTTPException(400, "empty message")
        cur = runner.get(sid)
        if cur is not None and not (body.client_id and cur.client_id == body.client_id):
            raise HTTPException(409, "still replying to your previous message")
        turn = cur or runner.start(sid, body.text, body.client_id)

        async def gen():
            # The turn runs detached: a dropped connection (navigating away) ends only this tail, not the reply.
            async for ev in turn.tail():
                yield json.dumps(ev) + chr(10)

        return StreamingResponse(gen(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @r.get("/sessions/{sid}/stream")
    async def reattach(sid: str, after: int = 0):
        """Re-attach to the turn that is still replying (e.g. after coming back to the chat). 204-like empty stream if none."""
        await need_session(sid)
        turn = runner.get(sid)

        async def gen():
            if turn is not None:
                async for ev in turn.tail(after):
                    yield json.dumps(ev) + chr(10)

        return StreamingResponse(gen(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @r.post("/sessions/{sid}/stop")
    async def stop_session(sid: str):
        await need_session(sid)
        return {"stopped": runner.stop(sid)}

    def files():
        if getattr(chat, "attachments", None) is None:
            raise HTTPException(404, "file attachments are not enabled")
        return chat.attachments

    @r.get("/attachments/settings")
    async def file_settings():
        return {"docling_installed": parsing.docling_available(), "docling_enabled": await store.a.get_setting("docling.enabled", "0") == "1",
                "rapidocr_installed": ocr.engine_available()[0]}  # P45-07: images fall back to RapidOCR when Docling is off

    @r.put("/attachments/settings")
    async def set_file_settings(b: FileSettings):
        if b.docling_enabled and not parsing.docling_available():
            raise HTTPException(400, "Docling is not installed. Run: pip install docling")
        await store.a.set_setting("docling.enabled", "1" if b.docling_enabled else "0")
        return await file_settings()

    @r.get("/sessions/{sid}/attachments")
    async def list_files(sid: str):
        await need_session(sid)
        return {"attachments": await A(files()).list(sid)}

    @r.post("/sessions/{sid}/attachments")
    async def add_file(sid: str, file: UploadFile):
        await need_session(sid)
        data = await file.read(10 * 1024 ** 2 + 1)
        return await A(files()).add(sid, file.filename or "file", data)

    @r.delete("/sessions/{sid}/attachments/{aid}", status_code=204)
    async def remove_file(sid: str, aid: str):
        await need_session(sid)
        await A(files()).delete(sid, aid)

    @r.post("/messages/{mid}/confirm")
    async def confirm(mid: int):
        try:
            return {"task_id": await A(chat).confirm(mid)}
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from ex

    @r.post("/messages/{mid}/view")
    async def relayout(mid: int, body: Relayout | None = None):
        """ADR-013 D8 "Show as...": lay one reply out again (auto, table, chart, points, steps, compare, story, text)."""
        try:
            return await chat.relayout(mid, (body.as_ if body else None) or "auto")
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from ex

    @r.post("/messages/{mid}/ask")
    async def ask(mid: int):
        try:
            await A(chat).ask_location(mid)
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from ex
        return {"ok": True}

    @r.post("/messages/{mid}/start")
    async def start(mid: int, body: Start | None = None):
        try:
            path = await aio.run_blocking(validate_folder, body.path) if body and body.path else None
            return {"task_id": await A(chat).start(mid, path)}
        except ValueError as ex:
            raise HTTPException(400, str(ex)) from ex

    @r.post("/task-session/{tid}")
    async def task_session(tid: int):
        if not await store.a.get_task(tid):
            raise HTTPException(404, "task not found")
        return {"id": await store.a.task_session(tid)}

    return r
