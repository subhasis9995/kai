"""HTTP API for technical blog posts (PBW-15 / BW-6): start, list, read, download, cancel, resume. Mirrors `study.api`."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .. import aio
from ..errors import Conflict, Validation

HEAVY = ("research_summary", "draft_markdown", "final_markdown", "visual_prompts", "code_snippets")


class ReviseIn(BaseModel):
    instruction: str = Field(..., max_length=500)


class StartIn(BaseModel):
    topic: str = Field(..., max_length=500)
    session: str = ""
    stack: str = ""
    audience: str = ""
    blog_type: str = ""


def make_blog_api(svc) -> APIRouter:
    r = APIRouter(prefix="/api/blog")

    @r.post("")
    async def start(body: StartIn):
        if len(body.topic.strip()) < 2:
            raise Validation("Say what the blog post should be about.")
        bid = await svc.start(body.topic.strip(), session=body.session, stack=body.stack, audience=body.audience, blog_type=body.blog_type, new_chat=not body.session)
        return await aio.run_blocking(svc.get, bid)

    @r.get("")
    async def posts(limit: int = 50):
        rows = await aio.run_blocking(svc.list, max(1, min(limit, 200)))
        return {"posts": [{k: v for k, v in p.items() if k not in HEAVY} for p in rows]}

    @r.get("/{bid}")
    async def post(bid: str):
        return await aio.run_blocking(svc.get, bid)

    @r.get("/{bid}/markdown")
    async def markdown(bid: str):
        p = await aio.run_blocking(svc.get, bid)
        text = p["final_markdown"] or p["draft_markdown"]
        if not text:
            raise Conflict("This post has no text yet.", f"It is {p['status']}.")
        return PlainTextResponse(text, headers={"Content-Disposition": f'attachment; filename="{p["slug"] or "post"}.md"'}, media_type="text/markdown; charset=utf-8")

    @r.post("/{bid}/cancel")
    async def cancel(bid: str):
        return await svc.cancel(bid)

    @r.post("/{bid}/resume")
    async def resume(bid: str):
        return await svc.resume(bid)

    @r.post("/{bid}/revise")
    async def revise(bid: str, body: ReviseIn):
        return await svc.revise(bid, body.instruction)

    return r
