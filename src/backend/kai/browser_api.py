"""Browser API: runs (goal -> result), sessions list, live view + human takeover (A-BR5..BR7)."""
from fastapi import APIRouter, Response
from pydantic import BaseModel

from . import aio
from .api_util import A
from .browser.profile_import import locate_profiles
from .browser.recipes import build_recipe
from .errors import Validation
from .policy import Ctx


class RunBody(BaseModel):
    goal: str
    session_id: str | None = None


class ResumeBody(BaseModel):
    note: str = ""


class OpenBody(BaseModel):
    url: str = ""


class InputBody(BaseModel):
    kind: str  # click | text | key | scroll
    x: float | None = None
    y: float | None = None
    text: str | None = None
    key: str | None = None
    dy: int | None = None


class RecipeBody(BaseModel):
    name: str
    params: dict[str, str] = {}
    description: str = ""


class ReplayBody(BaseModel):
    params: dict[str, str] = {}


class AttachBody(BaseModel):
    cdp_url: str = "http://127.0.0.1:9222"
    url: str = ""


class NavBody(BaseModel):
    url: str


class TakeoverBody(BaseModel):
    active: bool


class ImportBody(BaseModel):
    path: str
    domains: list[str] = []
    session_id: str = ""


class WipeBody(BaseModel):
    session_id: str = ""


def make_browser_api(b, audit) -> APIRouter:
    r = APIRouter()
    m, runs = b.manager, b.runs

    @r.post("/api/browser/runs")
    async def start(body: RunBody):
        if not body.goal.strip():
            raise Validation("goal is required")
        return await A(runs).start(body.goal.strip(), body.session_id)

    @r.get("/api/browser/runs")
    async def list_runs():
        return {"runs": await A(runs).list()}

    @r.get("/api/browser/runs/{rid}")
    async def get_run(rid: str):
        return await A(runs).get(rid)

    @r.get("/api/browser/runs/{rid}/diagnostics")
    async def diagnostics(rid: str):
        """Everything for a bug report about one run; typed text, secrets and URL queries are redacted (PB-24)."""
        return await A(runs).diagnostics(rid)

    @r.post("/api/browser/runs/{rid}/resume")
    async def resume(rid: str, body: ResumeBody | None = None):
        return await A(runs).resume(rid, (body.note if body else ""))

    @r.post("/api/browser/runs/{rid}/pause")
    async def pause(rid: str):
        return await A(runs).pause(rid)

    @r.post("/api/browser/runs/{rid}/cancel")
    async def cancel(rid: str):
        return await A(runs).cancel(rid)

    @r.get("/api/browser/runs/{rid}/replay")
    async def replay(rid: str):
        return await aio.run_blocking(b.replay.view, rid)

    @r.get("/api/browser/runs/{rid}/replay/frames/{name}")
    async def replay_frame(rid: str, name: str):
        p = await aio.run_blocking(b.replay.frame_path, rid, name)
        return Response(await aio.run_blocking(p.read_bytes), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @r.delete("/api/browser/runs/{rid}/replay")
    async def delete_replay(rid: str):
        await aio.run_blocking(b.replay.delete, rid)
        await A(audit).record("user", "browser.replay.delete", rid)
        return {"run_id": rid, "deleted": True}

    def _profile_path(path: str) -> str:
        """Only cookie databases of real Chrome/Edge profiles found on this PC: the API never reads arbitrary files."""
        if path not in {p["path"] for p in locate_profiles()}:
            raise Validation("that is not a known Chrome/Edge profile", "Pick one from the list")
        return path

    @r.get("/api/browser/import/profiles")
    async def import_profiles():
        return {"profiles": await aio.run_blocking(locate_profiles), "imported": b.importer.imported_domains()}

    @r.post("/api/browser/import/preview")
    async def import_preview(body: ImportBody):
        path = _profile_path(body.path)
        return await aio.run_blocking(b.importer.preview, path, body.domains)

    @r.post("/api/browser/import")
    async def import_cookies(body: ImportBody):
        path = _profile_path(body.path)
        return await A(b.importer).import_cookies(body.session_id, path, body.domains)

    @r.delete("/api/browser/import")
    async def wipe_import(body: WipeBody):
        return await A(b.importer).wipe(body.session_id)

    @r.get("/api/browser/sessions")
    async def sessions():
        return {"sessions": await A(m).list(), "saved": await A(m).saved(), "takeover": sorted(b.gate.takeover)}

    @r.post("/api/browser/sessions")
    async def open_session(body: OpenBody):
        return await A(m).open(body.url)

    @r.post("/api/browser/runs/{rid}/recipe")
    async def save_recipe(rid: str, body: RecipeBody):
        run = await A(runs).get(rid)
        steps = build_recipe(run["trace"], body.params)
        return await A(b.recipes).save(body.name, steps, list(body.params), body.description or run["goal"], rid)

    @r.get("/api/browser/recipes")
    async def list_recipes():
        return {"recipes": await A(b.recipes).list()}

    @r.get("/api/browser/recipes/{name}")
    async def get_recipe(name: str):
        return await A(b.recipes).get(name)

    @r.post("/api/browser/recipes/{name}/run")
    async def run_recipe(name: str, body: ReplayBody):
        res = await A(b.replayer).run(await A(b.recipes).get(name), body.params, Ctx(autonomy=await A(b).autonomy()))
        await A(audit).record("user", "recipe.run", name, outcome="ok" if res.status == "done" else "skipped",
                     meta={"status": res.status})
        return {"status": res.status, "index": res.index, "detail": res.detail, "review_id": res.review_id, "log": res.log,
                "drift": res.drift}

    @r.post("/api/browser/attach")
    async def attach(body: AttachBody):
        """User-initiated only: use my own logged-in browser (needs --remote-debugging-port). Audited."""
        out = await A(m).attach(body.cdp_url, body.url)
        await A(audit).record("user", "browser.attach.api", out["id"])
        return out

    @r.delete("/api/browser/sessions/{sid}")
    async def close_session(sid: str):
        return await A(m).close(sid)

    @r.get("/api/browser/sessions/{sid}/screenshot")
    async def screenshot(sid: str, fmt: str = "jpeg"):
        png = await A(m).screenshot(sid, "jpeg" if fmt == "jpeg" else "png")
        return Response(png, media_type="image/jpeg" if fmt == "jpeg" else "image/png",
                        headers={"Cache-Control": "no-store"})

    @r.get("/api/browser/sessions/{sid}/snapshot")
    async def snapshot(sid: str):
        s = await A(m).snapshot(sid)
        return {"url": s["url"], "title": s["title"], "elements": s["elements"][:100], "scroll": s["scroll"]}

    @r.post("/api/browser/sessions/{sid}/takeover")
    async def takeover(sid: str, body: TakeoverBody):
        await A(m)._get(sid)
        if body.active:
            b.gate.takeover.add(sid)
            await A(audit).record("user", "browser.takeover", sid)
        else:
            await A(runs).release_takeover(sid)
        return {"takeover": sorted(b.gate.takeover)}

    @r.post("/api/browser/sessions/{sid}/input")
    async def send_input(sid: str, body: InputBody):
        if sid not in b.gate.takeover:
            raise Validation("take control first", "Press Take control before typing or clicking in the browser")
        kw = {k: v for k, v in body.model_dump().items() if k != "kind" and v is not None}
        try:
            out = await A(m).input_at(sid, body.kind, **kw)
        except KeyError as e:
            raise Validation(f"missing field {e}") from e
        await A(audit).record("user", "browser.input", sid, meta={"kind": body.kind})
        return out

    @r.post("/api/browser/sessions/{sid}/navigate")
    async def navigate(sid: str, body: NavBody):
        if sid not in b.gate.takeover:
            raise Validation("take control first")
        return await A(m).navigate(sid, body.url)

    return r
