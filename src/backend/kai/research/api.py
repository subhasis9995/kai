"""HTTP API for deep research reports (R-4, R-7 / PR-10): start, list, read, download, pause, resume, cancel, approve, edit the plan, ask, deepen."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .. import aio
from ..errors import Conflict, Validation

HEAVY = ("report", "markdown")


class StartIn(BaseModel):
    topic: str = Field(..., max_length=500)
    session: str = ""
    lens: str = ""
    depth: str = ""


class QuestionIn(BaseModel):
    question: str = Field(..., max_length=300)
    section: str = ""


class SettingsIn(BaseModel):
    budget_usd: float | None = Field(default=None, ge=0.1, le=30)
    approve_plan: str | None = None


class TextIn(BaseModel):
    text: str = Field(..., max_length=500)


def _public(row: dict, light: bool = False) -> dict:
    flags = {k: v for k, v in row["flags"].items() if k not in ("draft", "extra")}
    out = {**row, "flags": flags}
    if light:
        out = {k: v for k, v in out.items() if k not in HEAVY}
        out["flags"] = {k: v for k, v in flags.items() if k in ("approved", "deepen", "notes")}
    return out


def make_research_api(svc) -> APIRouter:
    r = APIRouter(prefix="/api/research")

    async def one(rid: str) -> dict:
        row = _public(await aio.run_blocking(svc.get, rid))
        row["sources"] = await aio.run_blocking(svc.sources, rid)
        row["tokens"] = (await aio.run_blocking(svc.tokens, [rid])).get(rid)
        return row

    @r.post("")
    async def start(body: StartIn):
        if len(body.topic.strip()) < 2:
            raise Validation("Say what to research.")
        rid = await svc.start(body.topic.strip(), session=body.session, lens=body.lens, depth=body.depth, new_chat=not body.session)
        return await one(rid)

    @r.get("/settings")
    async def get_settings():
        return await aio.run_blocking(svc.get_settings)

    @r.put("/settings")
    async def put_settings(body: SettingsIn):
        return await aio.run_blocking(svc.set_settings, body.budget_usd, body.approve_plan)

    @r.get("")
    async def reports(limit: int = 50):
        rows = await aio.run_blocking(svc.list, max(1, min(limit, 200)))
        used = await aio.run_blocking(svc.tokens, [x["id"] for x in rows])
        return {"reports": [{**_public(x, light=True), "tokens": used.get(x["id"])} for x in rows]}

    @r.get("/{rid}")
    async def report(rid: str):
        return await one(rid)

    @r.get("/{rid}/markdown")
    async def markdown(rid: str):
        row = await aio.run_blocking(svc.get, rid)
        if not row["markdown"]:
            raise Conflict("This report has no text yet.", f"It is {row['status']}.")
        slug = "".join(c if c.isalnum() else "-" for c in (row["title"] or row["topic"]).lower()).strip("-")[:60] or "report"
        return PlainTextResponse(row["markdown"], headers={"Content-Disposition": f'attachment; filename="{slug}.md"'}, media_type="text/markdown; charset=utf-8")

    @r.post("/{rid}/pause")
    async def pause(rid: str):
        await svc.pause(rid)
        return await one(rid)

    @r.post("/{rid}/resume")
    async def resume(rid: str):
        await svc.resume(rid)
        return await one(rid)

    @r.post("/{rid}/approve")
    async def approve(rid: str):
        await svc.approve(rid)
        return await one(rid)

    @r.post("/{rid}/cancel")
    async def cancel(rid: str):
        await svc.cancel(rid)
        return await one(rid)

    @r.post("/{rid}/questions")
    async def add_question(rid: str, body: QuestionIn):
        await aio.run_blocking(svc.add_question, rid, body.question, body.section)
        return await one(rid)

    @r.delete("/{rid}/questions/{uid}")
    async def remove_question(rid: str, uid: str):
        await aio.run_blocking(svc.remove_question, rid, uid)
        return await one(rid)

    @r.post("/{rid}/ask")
    async def ask(rid: str, body: TextIn):
        return await svc.answer_question(rid, body.text)

    @r.post("/{rid}/deepen")
    async def deepen(rid: str, body: TextIn):
        await svc.deepen(rid, body.text)
        return await one(rid)

    return r
