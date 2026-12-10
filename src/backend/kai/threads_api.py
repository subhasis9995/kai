"""Threads (A-CH4): main conversation, archive/restore, permanent delete, markdown export. Additive to chat_api."""
import datetime
import sqlite3

from fastapi import APIRouter, Response
from pydantic import BaseModel

from .api_util import A
from .errors import Conflict, NotFound, Validation

MAIN_KEY = "chat.main_session"


class Confirm(BaseModel):
    confirm: bool = False


def make_threads_api(store, audit) -> APIRouter:
    r = APIRouter(prefix="/api/chat")
    aud = A(audit)

    async def row(sid):
        s = await store.a.get_session(sid)
        if not s:
            raise NotFound("chat not found")
        return s

    @r.get("/threads")
    async def threads():
        main = await store.a.get_setting(MAIN_KEY)
        rows = await store.a.list_sessions()
        rows.sort(key=lambda s: (s["id"] != main,))
        return {"threads": [{**s, "is_main": s["id"] == main} for s in rows], "main": main}

    @r.post("/main")
    async def ensure_main():
        """The main conversation: created on first use and remembered."""
        main = await store.a.get_setting(MAIN_KEY)
        s = await store.a.get_session(main) if main else None
        if not s or s["archived"]:
            main = await store.a.create_session("Main conversation")
            await store.a.set_setting(MAIN_KEY, main)
        return {"id": main}

    @r.put("/sessions/{sid}/main")
    async def set_main(sid: str):
        s = await row(sid)
        if s["archived"]:
            raise Conflict("restore the chat first")
        await store.a.set_setting(MAIN_KEY, sid)
        await aud.record("user", "chat.main", sid)
        return {"main": sid}

    @r.get("/archived")
    async def archived():
        rows = await store.atx(lambda c: [dict(x) for x in c.execute(
            "select * from chat_session where archived=1 and task_id is null order by updated_at desc")])
        return {"threads": rows}

    @r.delete("/archived")
    async def delete_all_archived(confirm: bool = False):
        """Destructive: purge all archived chats and messages forever."""
        if not confirm:
            raise Validation("this deletes all archived chats for good", "Repeat the request with confirm=true")
        rows = await store.atx(lambda c: [dict(x) for x in c.execute(
            "select id from chat_session where archived=1 and task_id is null")])
        count = 0
        main = await store.a.get_setting(MAIN_KEY)
        for s in rows:
            sid = s["id"]
            await store.atx(lambda c, sid=sid: _purge(c, sid))
            if main == sid:
                await store.a.delete_setting(MAIN_KEY)
                main = None
            count += 1
        await aud.record("user", "chat.delete_all_archived", "all", meta={"deleted": count})
        return {"deleted": count}

    @r.post("/clear")
    async def clear_all_chats():
        """Archive all active chats so the workspace starts fresh."""
        rows = await store.atx(lambda c: [dict(x) for x in c.execute(
            "select id from chat_session where (archived=0 or archived is null) and task_id is null")])
        count = 0
        for s in rows:
            await store.a.archive_session(s["id"])
            count += 1
        await aud.record("user", "chat.clear_all", "all", meta={"archived": count})
        return {"archived": count}

    @r.post("/sessions/{sid}/restore")
    async def restore(sid: str):
        s = await row(sid)
        if not s["archived"]:
            raise Conflict("this chat is not archived")
        await store.atx(lambda c: c.execute("update chat_session set archived=0 where id=?", (sid,)))
        await aud.record("user", "chat.restore", sid)
        return await store.a.get_session(sid)

    def _purge(c, sid):
        n = c.execute("delete from chat_message where session=?", (sid,)).rowcount
        c.execute("delete from chat_session where id=?", (sid,))
        try:    # attached files are temporary and die with the chat
            c.execute("delete from attachment_chunk where session_id=?", (sid,))
            c.execute("delete from attachment where session_id=?", (sid,))
        except sqlite3.OperationalError:
            pass    # attachments not enabled in this build
        return n

    @r.delete("/sessions/{sid}/permanent")
    async def delete_forever(sid: str, confirm: bool = False):
        """Destructive: needs an explicit confirm=true (A-X7). Only archived chats can be deleted for good."""
        s = await row(sid)
        if not confirm:
            raise Validation("this deletes the chat and its messages for good", "Repeat the request with confirm=true")
        if not s["archived"]:
            raise Conflict("archive the chat first")
        n = await store.atx(lambda c: _purge(c, sid))
        if await store.a.get_setting(MAIN_KEY) == sid:
            await store.a.delete_setting(MAIN_KEY)
        await aud.record("user", "chat.delete", sid, meta={"messages": n})
        return {"deleted": sid, "messages": n}

    @r.get("/sessions/{sid}/export.md")
    async def export(sid: str):
        s = await row(sid)
        lines = [f"# {s['title']}", f"_Exported {datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}_", ""]
        for m in await store.a.get_chat(sid):
            if m["kind"] not in ("text", "search", "task", "proposal", "tasklist"):
                continue
            who = "**You**" if m["role"] == "user" else "**Assistant**"
            lines += [f"{who} · {m['ts'][:16].replace('T', ' ')}", "", m["content"].strip(), ""]
        name = "".join(c if c.isalnum() or c in "-_ " else "_" for c in s["title"])[:60].strip() or "chat"
        await aud.record("user", "chat.export", sid)
        return Response(chr(10).join(lines), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}.md"'})

    @r.get("/sessions/{sid}/search")
    async def search(sid: str, q: str = ""):
        await row(sid)
        if not q.strip():
            return {"messages": []}
        like = "%" + q.lower().replace("%", "").replace("_", "") + "%"
        rows = await store.atx(lambda c: [dict(x) for x in c.execute(
            "select id, role, content, ts from chat_message where session=? and lower(content) like ? order by id limit 50", (sid, like))])
        return {"messages": rows}

    return r
