"""Brain API (ADR-015): what the brain can use right now and what it learned. Read-only; the explorer can be run on demand."""
from fastapi import APIRouter

from .. import aio


def make_onebrain_api(brain, journeys, explorer=None) -> APIRouter:
    r = APIRouter()

    @r.get("/api/brain/capabilities")
    async def capabilities():
        cat = await aio.run_blocking(brain.catalog)
        caps = sorted((c.as_dict() for c in cat.all()), key=lambda c: (not c["healthy"], c["kind"], c["name"]))
        return {"capabilities": caps, "healthy": sum(1 for c in caps if c["healthy"]), "total": len(caps)}

    @r.get("/api/brain/journeys")
    async def recent(limit: int = 50):
        rows = await aio.run_blocking(journeys.recent, max(1, min(limit, 300)))
        return {"journeys": [{k: j[k] for k in ("id", "ts", "origin", "query", "intent", "shape", "capabilities", "outcome", "tier", "ms",
                                                "lessons", "fb_signal") if k in j} for j in rows]}

    @r.get("/api/brain/select")
    async def select(q: str):
        """Which capabilities would the brain offer for this text (no model call)."""
        return brain.select(q).as_meta()

    if explorer is not None:
        @r.post("/api/brain/explore")
        async def explore():
            return await explorer.run()

    return r
