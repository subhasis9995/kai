"""Memory API + page (A-M1..M3): view, add, edit, pin, forget; style paragraph; sharing toggle."""
from fastapi import APIRouter
from pydantic import BaseModel

from . import aio
from .api_util import A
from .errors import NotFound, Validation
from .worker_policy import capabilities, choose_worker


class New(BaseModel):
    text: str
    kind: str = "fact"


class Edit(BaseModel):
    text: str | None = None
    kind: str | None = None


class Flag(BaseModel):
    value: bool = True


class Forget(BaseModel):
    query: str
    confirm: bool = False
    ids: list[int] = []


class Text(BaseModel):
    text: str = ""


class RejectIn(BaseModel):
    a: str
    b: str
    kind: str


def make_memory_api(memory, style, audit, store, brain=None, dream=None, executive=None, registry=None, prefs=None) -> APIRouter:
    r = APIRouter()
    mem, sty, aud = A(memory), A(style), A(audit)
    if brain is not None:   # PD-15 / DB-M6 hygiene
        brn = A(brain)

        @r.get("/api/memory/export")
        async def export():
            return await brn.export()

        @r.post("/api/memory/forget")
        async def forget(f: Forget):
            """Preview first; delete only the previewed rows the caller names with confirm=true."""
            prev = await brn.forget_preview(f.query)
            if not f.confirm:
                return {"preview": prev, "deleted": 0}
            if not f.ids:
                raise Validation("Say which previewed memories to forget.", "Repeat with the ids from the preview.")
            keep = [p for p in prev if p["id"] in f.ids and p["source"] == "memory"]
            return {"preview": [], "deleted": await brn.forget(keep, audit, f.query)}

        @r.get("/api/brain/history")
        async def history(subject: str, predicate: str):
            return {"history": await brn.history(subject, predicate)}

        if executive is not None:   # PD-40: what to do next, with reasons
            exe = A(executive)

            @r.get("/api/brain/rank")
            async def rank(limit: int = 10, kind: str | None = None):
                items = await exe.rank(limit=max(1, min(limit, 50)), kinds={kind} if kind else None)
                return {"items": [{"kind": i.kind, "ref": i.ref, "title": i.title, "score": i.score, "reason": i.reason} for i in items]}

        if registry is not None:   # PD-44: which worker would take this task, and why
            @r.get("/api/brain/worker")
            async def worker(task: str):
                return choose_worker(task, capabilities(registry))

        @r.get("/api/brain/entities")
        async def entities():
            return await brn.entity_graph()

        if prefs is not None:   # PD-72: suggestions learned from feedback; nothing applies until accepted
            prf = A(prefs)

            @r.get("/api/brain/preferences")
            async def pending_prefs():
                return {"suggestions": await prf.pending()}

            @r.post("/api/brain/preferences/{pid}/accept")
            async def accept_pref(pid: int):
                out = await prf.accept(pid)
                await aud.record("user", "brain.preference.accept", str(pid))
                return out

            @r.post("/api/brain/preferences/{pid}/decline")
            async def decline_pref(pid: int):
                out = await prf.decline(pid)
                await aud.record("user", "brain.preference.decline", str(pid))
                return out

        @r.get("/api/brain/health")
        async def health():
            return await brn.health()

    if dream is not None:   # PD-24: lessons the dream pass wrote from failed runs, for the user to keep or reject
        drm = A(dream)

        @r.get("/api/brain/lessons")
        async def lessons():
            return {"lessons": await drm.lessons()}

        @r.delete("/api/brain/lessons/{lid}")
        async def reject_lesson(lid: int):
            if not await drm.reject_lesson(lid):
                raise NotFound(f"Lesson {lid} not found.")
            await aud.record("user", "brain.lesson.reject", str(lid))
            return {"ok": True}

        @r.get("/api/brain/dream/journal")
        async def dream_journal(limit: int = 20):
            return {"journal": await drm.journal(limit=max(1, min(limit, 100)))}

        @r.post("/api/brain/dream/reject")
        async def dream_reject(req: RejectIn):
            if not req.a or not req.b or not req.kind:
                raise Validation("Missing fields", "Provide a, b, and kind.")
            await drm.reject(req.a, req.b, req.kind)
            return {"ok": True}

    @r.get("/api/memory")
    async def list_memory(q: str | None = None, kind: str | None = None):
        return {"memories": await mem.list(q=q, kind=kind), "share_claude": await mem.share_with_claude()}

    @r.post("/api/memory/reembed")
    async def reembed():
        n = await aio.run_blocking(memory.reembed_fallback)
        return {"reembedded": n}

    @r.post("/api/memory")
    async def add(n: New):
        mid = await mem.add(n.text, n.kind, confidence=1.0, source="user")
        await aud.record("user", "memory.add", str(mid), meta={"kind": n.kind})
        return await mem.get(mid)

    @r.put("/api/memory/share")
    async def share(f: Flag):
        await mem.set_share_with_claude(f.value)
        await aud.record("user", "memory.share", "claude", meta={"on": f.value})
        return {"share_claude": await mem.share_with_claude()}

    @r.get("/api/memory/style")
    async def get_style():
        return {"text": await sty.get(), "locked": await sty.locked(), "updated": await store.a.get_setting("style.updated")}

    @r.put("/api/memory/style")
    async def put_style(t: Text):
        await sty.set(t.text)
        return {"text": await sty.get(), "locked": await sty.locked()}

    @r.put("/api/memory/style/lock")
    async def lock_style(f: Flag):
        await sty.set_locked(f.value)
        return {"locked": await sty.locked()}

    @r.put("/api/memory/{mid}")
    async def edit(mid: int, e: Edit):
        if e.text is None and e.kind is None:
            raise Validation("Nothing to change.")
        cur = await mem.get(mid)
        await mem.update(mid, e.text if e.text is not None else cur["text"], e.kind)
        await aud.record("user", "memory.edit", str(mid))
        return await mem.get(mid)

    @r.post("/api/memory/{mid}/pin")
    async def pin(mid: int, f: Flag):
        await mem.pin(mid, f.value)
        return await mem.get(mid)

    @r.delete("/api/memory/{mid}")
    async def delete(mid: int, hard: bool = False, confirm: bool = False):
        if hard:
            if not confirm:  # A-X7: destructive actions need an explicit confirmation
                raise Validation("Forgetting for good needs confirmation.", "Repeat with confirm=true.")
            await mem.purge(mid)
        else:
            await mem.delete(mid)
        await aud.record("user", "memory.delete", str(mid), meta={"hard": hard})
        return {"deleted": mid}

    return r
