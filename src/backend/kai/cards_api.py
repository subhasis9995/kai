"""Cards + jobs API (A-C2, A-S5). The pages live in the React app (ui/).."""
from fastapi import APIRouter
from pydantic import BaseModel

from .errors import Conflict
from .xcall import offload


class Flag(BaseModel):
    value: bool = True


def make_cards_api(store, cards, scheduler, audit, on_feedback=None) -> APIRouter:
    r = APIRouter()

    @r.get("/api/cards")
    @offload
    def list_cards(day: str | None = None, kind: str | None = None, category: str | None = None, q: str | None = None,
                   starred: bool = False, limit: int = 200):
        rows = cards.list(day=day, kind=kind, category=category, q=q, starred=starred, limit=limit)
        return {"cards": rows, "counts": cards.counts(day) if day else None}

    @r.get("/api/cards/days")
    @offload
    def days():
        return {"days": cards.days()}

    @r.post("/api/cards/{cid}/read")
    @offload
    def read(cid: int, f: Flag):
        cards.mark_read(cid, f.value)
        return cards.get(cid)

    @r.post("/api/cards/{cid}/star")
    @offload
    def star(cid: int, f: Flag):
        cards.star(cid, f.value)
        audit.record("user", "card.star", str(cid))
        if on_feedback and f.value:
            on_feedback(cards.get(cid), "star")
        return cards.get(cid)

    @r.post("/api/cards/{cid}/dismiss")
    @offload
    def dismiss(cid: int, f: Flag):
        cards.dismiss(cid, f.value)
        audit.record("user", "card.dismiss", str(cid))
        if on_feedback and f.value:
            on_feedback(cards.get(cid), "dismiss")
        return cards.get(cid)

    @r.post("/api/cards/{cid}/discuss")
    @offload
    def discuss(cid: int):
        c = cards.get(cid)
        sid = f"card-{cid}"
        if store.get_session(sid) is None:
            store.create_session(title=c["title"][:60], sid=sid)
            src = "\n".join(f"[{s['n']}] {s['title']} - {s['url']}" for s in c["sources"][:8] if s.get("url"))
            body = f"Let's talk about this card: **{c['title']}**\n\n{c['body']}" + (f"\n\nSources:\n{src}" if src else "")
            store.add_chat(sid, "assistant", "text", body, client_id="card-seed")
        return {"session_id": sid}

    @r.get("/api/jobs")
    @offload
    def jobs():
        return {"jobs": scheduler.status()}

    @r.post("/api/jobs/{name}/run", status_code=202)
    async def run_job(name: str):
        if not await scheduler.run_async(name):  # NotFound -> 404 via typed handler
            raise Conflict(f"{name} is already running.", "Wait for it to finish.")
        audit.record("user", "job.trigger", name)
        return {"started": True}

    @r.post("/api/jobs/{name}/enable")
    @offload
    def enable_job(name: str, f: Flag):
        scheduler.set_enabled(name, f.value)
        return next(j for j in scheduler.status() if j["name"] == name)

    return r
