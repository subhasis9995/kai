"""HTTP API for build jobs (SPEC-build BD-T2 / PBD-05): start, list, read (with the ticket board), artifacts, gates and controls, settings."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .. import aio
from ..errors import NotFound, Validation
from .service import ALL_GATES, BUDGET_HARD, REVISIONS

ARTIFACT_DIR = "_bmad-output"
ARTIFACT_EXT = (".md", ".toml")
ARTIFACT_CAP = 200_000


class StartIn(BaseModel):
    idea: str = Field(..., max_length=4000)
    workspace: str = ""
    session: str = ""
    title: str = Field(default="", max_length=80)


class ChangesIn(BaseModel):
    comment: str = Field(..., max_length=2000)


class PushIn(BaseModel):
    remote: str = Field(..., max_length=300)
    confirm: bool = False


class SettingsIn(BaseModel):
    budget_usd: float | None = Field(default=None, ge=0.5, le=BUDGET_HARD)
    run_usd: float | None = Field(default=None, ge=0.1, le=10)
    wall_minutes: float | None = Field(default=None, ge=1, le=1440)
    gates: list[str] | None = None


def list_artifacts(workspace: str) -> list[dict]:
    root = Path(workspace) / ARTIFACT_DIR
    if not root.is_dir():
        return []
    return [{"path": p.relative_to(root).as_posix(), "size": p.stat().st_size}
            for p in sorted(root.rglob("*")) if p.is_file() and p.suffix in ARTIFACT_EXT and not any(x.startswith(".") for x in p.relative_to(root).parts)]


def read_artifact(workspace: str, rel: str) -> str:
    root = (Path(workspace) / ARTIFACT_DIR).resolve()
    target = (root / rel).resolve()
    if root not in target.parents or target.suffix not in ARTIFACT_EXT or target.name.startswith(".") or not target.is_file():
        raise NotFound("No such document in this project.")
    return target.read_text(encoding="utf8", errors="replace")[:ARTIFACT_CAP]


def read_previous(workspace: str, rel: str) -> str:
    """The text a document had before the last "request changes" rewrote it (kept by `service.snapshot`); NotFound when there is none."""
    root = (Path(workspace) / ARTIFACT_DIR).resolve()
    target = (root / rel).resolve()
    if root not in target.parents or target.suffix not in ARTIFACT_EXT or any(x.startswith(".") for x in target.relative_to(root).parts):
        raise NotFound("No such document in this project.")
    rel_ok = target.relative_to(root)
    for snap in sorted((root / REVISIONS).glob("*"), key=lambda p: p.stat().st_mtime, reverse=True) if (root / REVISIONS).is_dir() else []:
        old = snap / rel_ok
        if old.is_file():
            return old.read_text(encoding="utf8", errors="replace")[:ARTIFACT_CAP]
    raise NotFound("This document has no earlier version.")


def make_build_api(svc) -> APIRouter:
    r = APIRouter(prefix="/api/build")

    async def one(jid: str) -> dict:
        row = await aio.run_blocking(svc.get, jid)
        board, err = None, ""
        try:
            board = await svc.board_of(jid)
        except Exception as e:  # noqa: BLE001 - the page still works while BMAD is not set up yet
            err = str(getattr(e, "message", "") or e)[:200]
        runner = getattr(svc, "runner_obj", None)
        return {**row, "board": board, "board_error": err, "tail": runner.tail(jid) if runner else ""}

    @r.post("")
    async def start(body: StartIn):
        idea = body.idea.strip()
        if len(idea) < 4:
            raise Validation("Say what to build.")
        ws = body.workspace.strip() or svc.default_workspace(idea)
        jid = await svc.start(idea, ws, session=body.session, title=body.title)
        return await one(jid)

    @r.get("/settings")
    async def get_settings():
        return svc.get_settings()

    @r.put("/settings")
    async def put_settings(body: SettingsIn):
        return svc.set_settings(budget_usd=body.budget_usd, run_usd=body.run_usd, wall_minutes=body.wall_minutes, gates=body.gates)

    @r.get("")
    async def jobs(limit: int = 50):
        rows = await aio.run_blocking(svc.list, max(1, min(limit, 200)))
        return {"jobs": rows}

    @r.get("/{jid}")
    async def job(jid: str):
        return await one(jid)

    @r.get("/{jid}/artifacts")
    async def artifacts(jid: str):
        return {"artifacts": list_artifacts((await aio.run_blocking(svc.get, jid))["workspace"])}

    @r.get("/{jid}/artifact")
    async def artifact(jid: str, path: str):
        text = read_artifact((await aio.run_blocking(svc.get, jid))["workspace"], path)
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")

    @r.get("/{jid}/artifact/previous")
    async def artifact_previous(jid: str, path: str):
        text = read_previous((await aio.run_blocking(svc.get, jid))["workspace"], path)
        return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")

    @r.post("/{jid}/approve")
    async def approve(jid: str):
        await svc.approve(jid)
        return await one(jid)

    @r.post("/{jid}/changes")
    async def changes(jid: str, body: ChangesIn):
        await svc.request_changes(jid, body.comment)
        return await one(jid)

    @r.post("/{jid}/pause")
    async def pause(jid: str):
        await svc.pause(jid)
        return await one(jid)

    @r.post("/{jid}/resume")
    async def resume(jid: str):
        await svc.resume(jid)
        return await one(jid)

    @r.post("/{jid}/push")
    async def push(jid: str, body: PushIn):
        await svc.push(jid, body.remote, confirm=body.confirm)
        return await one(jid)

    @r.post("/{jid}/cancel")
    async def cancel(jid: str):
        await svc.cancel(jid)
        return await one(jid)

    return r


__all__ = ["ALL_GATES", "make_build_api"]
