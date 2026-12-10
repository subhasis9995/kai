"""HTTP API for study courses (PST-19 / ST-12): `/api/study`. Errors are the app's typed errors (one plain sentence each)."""
import mimetypes

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from .. import aio
from ..errors import Conflict, NotFound
from . import settings, speech
from .export import to_html, to_markdown
from .narrate import narrate_section

CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; form-action 'none'"


class StartIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    session: str = ""
    confirm: bool = False
    mode: str = ""
    level: str = ""
    engine: str = ""


class AnswerIn(BaseModel):
    text: str = Field(max_length=500)


class PriorityIn(BaseModel):
    lesson: str


class ProgressIn(BaseModel):
    lesson: str
    section_idx: int | None = Field(default=None, ge=0, le=200)
    done: bool | None = None


class QuizIn(BaseModel):
    answers: dict[str, int]


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=speech.MAX_CHARS)
    voice: str = "female"
    rate: float = Field(default=1.0, ge=0.5, le=1.6)


class GradeIn(BaseModel):
    grade: str


class FocusIn(BaseModel):
    course: str
    lesson: str | None = None
    section: str | None = None
    selection: str = Field(default="", max_length=2000)


class RenameIn(BaseModel):
    title: str = Field(min_length=2, max_length=140)


class ArchiveIn(BaseModel):
    archived: bool = True


class SettingsIn(BaseModel):
    enabled: bool | None = None
    budget_usd: float | None = Field(default=None, ge=0.1, le=settings.HARD["study.budget_usd"])
    confirm_usd: float | None = Field(default=None, ge=0, le=settings.HARD["study.budget_usd"])
    max_lessons: int | None = Field(default=None, ge=1, le=settings.HARD["study.max_lessons"])
    concurrency: int | None = Field(default=None, ge=1, le=settings.HARD["study.concurrency"])
    images: bool | None = None
    default_mode: str | None = Field(default=None, pattern="^(|technical|general|exam)$")
    default_level: str | None = Field(default=None, pattern="^(|beginner|intermediate|advanced)$")


STAGE = {"study_scope": "Understanding the request", "study_research": "Reading sources", "study_curriculum": "Planning the course", "study_lesson": "Writing lessons",
         "study_repair": "Fixing diagrams and code", "study_quiz": "Quiz and flashcards", "study_ask": "Answering your questions", "study_variant": "Simpler versions and examples"}


def usage_rows(st, cid: str | None = None) -> list[dict]:
    """Model use of the study feature from the usage ledger: per stage for one course, or per course."""
    if cid:
        rows = st.conn.execute("select role, count(*) n, coalesce(sum(in_tokens),0) i, coalesce(sum(out_tokens),0) o, coalesce(sum(cost_usd),0) c from usage where feature='study' and ref=? group by role", (cid,)).fetchall()
        return [{"stage": STAGE.get(r["role"], r["role"]), "kind": r["role"], "calls": r["n"], "tokens": r["i"] + r["o"], "cost_usd": round(r["c"], 4)} for r in rows]
    rows = st.conn.execute("select ref, count(*) n, coalesce(sum(in_tokens+out_tokens),0) t, coalesce(sum(cost_usd),0) c from usage where feature='study' and ref!='' group by ref").fetchall()
    return [{"course": r["ref"], "calls": r["n"], "tokens": r["t"], "cost_usd": round(r["c"], 4)} for r in rows]


def make_study_api(svc, make_session=None) -> APIRouter:
    """`svc` is the `StudyCourses` service (with `.practice`, `.tutor`, `.assets` attached by `build_study`).
    `make_session(title) -> session id` creates the chat a course's reader talks in (set by the web app)."""
    r = APIRouter(prefix="/api/study")

    @r.post("/courses")
    async def start(body: StartIn):
        return await svc.start(body.text, session=body.session or None, confirm=body.confirm, mode=body.mode, level=body.level, engine=body.engine)

    @r.get("/courses")
    async def courses(limit: int = 50):
        return {"courses": await aio.run_blocking(svc.list, max(1, min(limit, 200)))}

    @r.get("/courses/{cid}")
    async def course(cid: str):
        return await aio.run_blocking(svc.get, cid, True)

    @r.patch("/courses/{cid}")
    async def rename(cid: str, body: RenameIn):
        return await aio.run_blocking(svc.rename, cid, body.title)

    @r.post("/courses/{cid}/archive")
    async def archive(cid: str, body: ArchiveIn):
        return await aio.run_blocking(svc.archive, cid, body.archived)

    @r.delete("/courses/{cid}", status_code=204)
    async def delete(cid: str):
        await aio.run_blocking(svc.delete, cid)

    @r.get("/courses/{cid}/lessons/{lid}")
    async def lesson(cid: str, lid: str):
        return await aio.run_blocking(svc.lesson, cid, lid)

    @r.post("/courses/{cid}/cancel")
    async def cancel(cid: str):
        return await svc.cancel(cid)

    @r.post("/courses/{cid}/resume")
    async def resume(cid: str):
        return await svc.resume(cid)

    @r.post("/courses/{cid}/answer")
    async def answer(cid: str, body: AnswerIn):
        return await svc.answer(cid, body.text)

    @r.post("/courses/{cid}/priority")
    async def priority(cid: str, body: PriorityIn):
        await aio.run_blocking(svc.prioritize, cid, body.lesson)
        return {"ok": True}

    @r.post("/courses/{cid}/lessons/{lid}/retry")
    async def retry(cid: str, lid: str):
        return await svc.retry_lesson(cid, lid)

    @r.post("/courses/{cid}/session")
    async def session(cid: str):
        """The chat this course's reader talks in: the one that started it, else a new one."""
        c = await aio.run_blocking(svc.ss.get_course, cid)
        if c["session"] and await aio.run_blocking(svc.st.get_session, c["session"]):
            return {"session": c["session"]}
        if make_session is None:
            raise Conflict("Chat is not available here.")
        sid = await make_session(f"Study: {c['subject']}"[:80])
        await aio.run_blocking(svc.ss.set_session, cid, sid)
        return {"session": sid}

    # ---- progress, practice ----------------------------------------------------------------------------------------
    @r.get("/courses/{cid}/progress")
    async def progress(cid: str):
        return {"progress": await aio.run_blocking(svc.ss.get_progress, cid)}

    @r.post("/courses/{cid}/progress")
    async def save_progress(cid: str, body: ProgressIn):
        await aio.run_blocking(svc.lesson, cid, body.lesson)
        await aio.run_blocking(svc.ss.save_progress, cid, body.lesson, body.section_idx, body.done)
        return {"progress": await aio.run_blocking(svc.ss.get_progress, cid)}

    @r.get("/courses/{cid}/quiz")
    async def quiz(cid: str, module: str = "", lesson: str = ""):
        qs = await aio.run_blocking(lambda: [q for q in svc.practice.quiz(cid, module or None) if not lesson or q["lesson"] == lesson])
        return {"questions": qs}

    @r.post("/courses/{cid}/quiz/submit")
    async def submit(cid: str, body: QuizIn):
        return await aio.run_blocking(svc.practice.submit, cid, body.answers)

    @r.get("/courses/{cid}/weak")
    async def weak(cid: str):
        return {"lessons": await aio.run_blocking(svc.practice.weak_lessons, cid)}

    @r.get("/courses/{cid}/cards")
    async def cards(cid: str, due: bool = False):
        return {"cards": await aio.run_blocking(svc.practice.due if due else svc.ss.list_cards, cid)}

    @r.get("/cards/due")
    async def due_all(limit: int = 50):
        cards = await aio.run_blocking(svc.practice.due, None, max(1, min(limit, 200)))
        courses = {c["id"]: c["title"] for c in await aio.run_blocking(svc.list, 100)}
        return {"count": len(cards), "cards": [{**c, "course_title": courses.get(c["course"], "")} for c in cards]}

    @r.post("/cards/{kid}/grade")
    async def grade(kid: str, body: GradeIn):
        return await aio.run_blocking(svc.practice.grade, kid, body.grade)

    # ---- settings and usage ----------------------------------------------------------------------------------------
    def _settings() -> dict:
        out = {k.split(".", 1)[1]: settings.get(svc.st, k) for k in settings.DEFAULTS}
        out["image_backend"] = bool(svc.assets is not None and svc.assets.imager is not None)
        out["caps"] = {k.split(".", 1)[1]: v for k, v in settings.HARD.items()}
        return out

    @r.get("/settings")
    async def get_settings():
        return await aio.run_blocking(_settings)

    @r.put("/settings")
    async def put_settings(body: SettingsIn):
        def save():
            for k, v in body.model_dump(exclude_none=True).items():
                svc.st.set_setting(f"study.{k}", v)
            return _settings()
        return await aio.run_blocking(save)

    @r.get("/usage")
    async def usage():
        titles = {c["id"]: c["title"] for c in await aio.run_blocking(svc.list, 200)}
        rows = await aio.run_blocking(usage_rows, svc.st)
        return {"courses": [{**x, "title": titles.get(x["course"], "(deleted course)")} for x in rows], "total_usd": round(sum(x["cost_usd"] for x in rows), 4)}

    @r.get("/courses/{cid}/usage")
    async def course_usage(cid: str):
        await aio.run_blocking(svc.ss.get_course, cid)
        rows = await aio.run_blocking(usage_rows, svc.st, cid)
        return {"stages": rows, "total_usd": round(sum(x["cost_usd"] for x in rows), 4), "spent_usd": (await aio.run_blocking(svc.ss.get_course, cid))["cost"]}

    # ---- what the reader has open ----------------------------------------------------------------------------------
    @r.put("/focus/{session}")
    async def set_focus(session: str, body: FocusIn):
        return await aio.run_blocking(svc.set_focus, session, body.course, body.lesson, body.section, body.selection)

    @r.delete("/focus/{session}", status_code=204)
    async def clear_focus(session: str):
        svc.focus.clear(session)

    # ---- read-aloud instructor ---------------------------------------------------------------------------------------
    @r.get("/courses/{cid}/lessons/{lid}/narration")
    async def narration(cid: str, lid: str, variant: str = "original"):
        """What the instructor says for every section of a lesson (diagrams, pictures and code explained, not read out)."""
        les = await aio.run_blocking(svc.lesson, cid, lid)
        out = []
        for i, s in enumerate(les.get("sections") or []):
            v = (les.get("variants") or {}).get(s["id"]) or {}
            blocks = v.get(variant) if variant in ("simple", "example") and v.get(variant) else s["blocks"]
            if variant == "example" and v.get("example"):
                blocks = [*s["blocks"], *v["example"]]
            out.append({"id": s["id"], **narrate_section(s["title"], blocks, first=i == 0)})
        return {"lesson": lid, "sections": out}

    @r.get("/narration/status")
    async def narration_status():
        return {"natural": await aio.run_blocking(speech.available), "voices": {k: v for k, v in speech.VOICES.items()}}

    @r.post("/narration/audio")
    async def narration_audio(body: SpeakIn):
        synth = getattr(svc, "synth", None) or speech.synthesize
        audio = await synth(body.text, body.voice, body.rate)
        return Response(audio, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})

    # ---- export and assets -----------------------------------------------------------------------------------------
    def _export(cid: str, fmt: str):
        c = svc.ss.get_course(cid)
        args = (c, svc.ss.list_modules(cid), svc.ss.list_lessons(cid), svc.ss.list_sources(cid))
        if fmt == "md":
            return to_markdown(*args), "md"
        if fmt == "html":
            return to_html(*args), "html"
        raise Conflict("Export as md or html.")

    @r.get("/courses/{cid}/export")
    async def export(cid: str, fmt: str = "md"):
        body, kind = await aio.run_blocking(_export, cid, fmt)
        name = f"course-{cid}.{kind}"
        if kind == "html":
            return HTMLResponse(body, headers={"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                                               "Content-Disposition": f'inline; filename="{name}"'})
        return PlainTextResponse(body, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"})

    @r.get("/assets/{aid}")
    async def asset(aid: str):
        a = await aio.run_blocking(svc.ss.get_asset, aid)
        path = svc.assets.image_path(a["course"], aid) if svc.assets is not None else None
        if a["kind"] != "image" or a["status"] != "ready" or path is None or not path.is_file():
            raise NotFound("That picture is not available.")
        mime = a["data"].get("mime") or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return FileResponse(path, media_type=mime, headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox",
                                                           "Cache-Control": "private, max-age=86400"})

    return r
