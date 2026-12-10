"""Skills + lessons JSON API for the UI (previously server-rendered HTML only)."""
from fastapi import APIRouter
from pydantic import BaseModel

from . import aio
from .api_util import A
from .errors import NotFound, Validation
from .output_api import validate_folder
from .skills import SkillError
from .xcall import xcall

STATUSES = {"active", "archived", "draft", "disabled"}


class StatusBody(BaseModel):
    status: str


class TextBody(BaseModel):
    text: str


class NewTask(BaseModel):
    message: str
    path: str | None = None


def make_library_api(skills, store, audit, skillchat=None) -> APIRouter:
    r = APIRouter()

    async def guard(fn, *a):
        try:
            return await xcall(fn, *a)
        except SkillError as e:
            msg = str(e)
            if msg.startswith("unknown skill"):
                raise NotFound(msg) from e
            raise Validation(msg) from e
        except FileNotFoundError as e:
            raise NotFound("Skill not found.") from e

    @r.get("/api/skills")
    async def list_skills():
        return {"skills": await A(skills).all_skills()}

    @r.get("/api/skills/{name}")
    async def read_skill(name: str):
        text = await guard(skills.read_skill, name)
        return {"name": name, "text": text, **(await guard(skills._meta, name))}

    @r.put("/api/skills/{name}/status")
    async def set_status(name: str, b: StatusBody):
        if b.status not in STATUSES:
            raise Validation("status must be active, disabled, archived or draft.")
        await guard(skills._meta, name)  # 404 if unknown
        try:
            await A(skills).set_status(name, b.status)
        except SkillError as e:   # PSK-17: a studio draft cannot go live without a matching verification
            raise Validation(str(e)) from e
        await A(audit).record("user", "skill.status", name, meta={"status": b.status})
        return {"name": name, **(await A(skills)._meta(name))}


    # ---- PSK-23: Skill Studio (author, trial, approve, discard, delete, restore). Model calls and audit rows happen inside the studio.
    if skillchat is not None:
        studio = skillchat.studio

        class AuthorBody(BaseModel):
            request: str
            force: bool = False

        class TrialBody(BaseModel):
            request: str = ""

        @r.get("/api/skill-trash")
        async def skill_trash():
            return {"trash": await A(skills).list_trash()}

        @r.post("/api/skills/author")
        async def author_skill(b: AuthorBody):
            if not b.request.strip():
                raise Validation("Say what the skill should do.")
            o = await studio.create(b.request.strip(), force=b.force)
            if o.kind == "need":
                return {"kind": "need", "message": o.message, "offer": o.need.verdict, "capability": o.need.capability}
            if o.kind in ("refused", "invalid", "error"):
                raise Validation(o.message or "The skill could not be drafted.")
            text, meta = skillchat.preview_of(o)
            return {"kind": o.kind, "name": o.name, "passed": o.passed, "text": text, **meta}

        @r.post("/api/skills/{name}/revise")
        async def revise_skill(name: str, b: TrialBody):
            await guard(skills._meta, name)
            if not b.request.strip():
                raise Validation("Say what to change.")
            o = await studio.revise(name, b.request.strip())
            if o.kind in ("refused", "error"):
                raise Validation(o.message)
            text, meta = skillchat.preview_of(o)
            return {"kind": o.kind, "name": o.name, "passed": o.passed, "text": text, **meta}

        @r.post("/api/skills/{name}/trial")
        async def trial_skill(name: str, b: TrialBody):
            await guard(skills._meta, name)
            o = await studio.try_run(name, b.request.strip() or name)
            return {"name": name, "passed": o.passed, "text": skillchat._tried(o)[0]}

        @r.post("/api/skills/{name}/review")
        async def review_skill(name: str):
            await guard(skills._meta, name)
            return await A(studio).review_saved(name)

        @r.post("/api/skills/{name}/approve")
        async def approve_skill(name: str):
            await guard(skills._meta, name)
            o = await studio.approve(name)
            if o.kind != "approved":
                raise Validation(o.message)
            return {"name": name, "message": o.message, **(await A(skills)._meta(name))}

        @r.post("/api/skills/{name}/discard")
        async def discard_skill(name: str):
            await guard(skills._meta, name)
            o = await studio.discard(name)
            if o.kind != "discarded":
                raise Validation(o.message)
            return {"name": name, "message": o.message}

        @r.delete("/api/skills/{name}")
        async def delete_skill(name: str, builtin: bool = False):
            await guard(skills._meta, name)
            o = await studio.delete(name, builtin_ok=builtin)
            if o.kind != "deleted":
                raise Validation(o.message)
            return {"name": name, "message": o.message}

        @r.post("/api/skills/{name}/restore")
        async def restore_skill(name: str):
            o = await studio.restore(name)
            if o.kind != "restored":
                raise Validation(o.message)
            return {"name": name, "message": o.message}

    @r.put("/api/skills/{name}")
    async def edit_skill(name: str, b: TextBody):
        if not b.text.strip():
            raise Validation("Skill text cannot be empty.")
        await guard(skills._meta, name)
        v = await A(skills).edit_skill(name, b.text.rstrip() + "\n")
        await A(audit).record("user", "skill.edit", name, meta={"version": v})
        return {"name": name, **(await A(skills)._meta(name))}

    @r.get("/api/skills/{name}/versions")
    async def list_versions(name: str):
        await guard(skills._meta, name)
        return {"versions": await A(skills).list_versions(name)}

    @r.get("/api/skills/{name}/diff")
    async def diff_versions(name: str, v1: int | None = None, v2: int | None = None):
        await guard(skills._meta, name)
        return {"diff": await A(skills).diff_versions(name, v1, v2)}

    class RollbackBody(BaseModel):
        target_version: int

    @r.post("/api/skills/{name}/rollback")
    async def rollback_skill(name: str, b: RollbackBody):
        await guard(skills._meta, name)
        new_v = await A(skills).rollback(name, b.target_version)
        await A(audit).record("user", "skill.rollback", name, meta={"target": b.target_version, "new_version": new_v})
        return {"name": name, "version": new_v, **(await A(skills)._meta(name))}

    @r.post("/api/skills/{name}/test-run")
    async def test_run_skill(name: str):
        await guard(skills._meta, name)
        comp = getattr(getattr(store, "services", None), "computer", None)
        browser = getattr(getattr(store, "services", None), "browser", None)
        res = await A(skills).test_run(name, computer=comp, browser=browser)
        await A(audit).record("user", "skill.test_run", name, meta={"ok": res.get("ok")})
        return res

    @r.post("/api/skills/{name}/enable")
    async def enable_skill(name: str):
        await guard(skills._meta, name)
        try:
            await A(skills).enable_skill(name)
        except SkillError as e:
            raise Validation(str(e)) from e
        await A(audit).record("user", "skill.enable", name)
        return {"name": name, **(await A(skills)._meta(name))}

    @r.post("/api/skills/{name}/disable")
    async def disable_skill(name: str):
        await guard(skills._meta, name)
        await A(skills).disable_skill(name)
        await A(audit).record("user", "skill.disable", name)
        return {"name": name, **(await A(skills)._meta(name))}

    @r.post("/api/tasks/submit")
    async def submit_task(b: NewTask):
        """Queue a task from the UI (same as /task in chat, minus the folder question)."""
        msg = b.message.strip()
        if not msg:
            raise Validation("Describe what the task should do.")
        try:
            path = await aio.run_blocking(validate_folder, b.path) if b.path else None
        except ValueError as e:
            raise Validation(str(e)) from e
        tid = await store.a.create_task("web", "me", msg, workspace=path)
        await A(audit).record("user", "task.submit", f"#{tid}")
        return {"id": tid}

    @r.get("/api/lessons")
    async def lessons():
        rows = await store.atx(lambda c: [dict(x) for x in c.execute("select * from lesson order by id desc limit 200").fetchall()])
        return {"lessons": rows}

    return r
