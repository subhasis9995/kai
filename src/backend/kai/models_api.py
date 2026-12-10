"""/api/models/*: hardware, installed models (with fit), catalog, Hugging Face, downloads, roles, tests, endpoints.

`make_models_api` only builds the shared closures (`prov`/`annotate`/`reclaim_mb`/`installed_names`/`rt`) and wires
one router; each route group below is a `_register_*` function that takes exactly the closures/collaborators it
needs, so no group is more than a screenful and none of them can reach state another group owns by accident."""
import re

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel

from .api_util import A
from .catalog import Catalog, CatalogError, hf_files, hf_search
from .fit import estimate_fit, measured_fit
from .hardware import detect_hardware
from .local_models import LocalModels
from .local_provider import get_local_runtime
from .model_config import ROLES
from .model_test import recommend_for_role, run_model_test
from .providers import ProviderError
from .runtime_mode import MODES, get_mode, set_mode
from .xcall import xcall


class Pull(BaseModel):
    model: str
    provider: str = "ollama"


class ModelRef(BaseModel):
    model: str
    provider: str = "ollama"


class DefaultLocalSet(BaseModel):
    provider: str = "ollama"
    model: str


class RoleSet(BaseModel):
    role: str
    provider: str = "ollama"
    model: str


class LocalInstall(BaseModel):
    variant: str


class LocalImport(BaseModel):
    name: str


class LocalDownload(BaseModel):
    tag: str


class ServerStart(BaseModel):
    model: str
    ctx: int = 8192


_VARIANT = re.compile(r"^[a-z0-9][a-z0-9._-]{0,30}$")
_HF_TAG = re.compile(r"^hf\.co/[A-Za-z0-9][\w.-]*/[\w.-]+:[A-Za-z0-9_]+$")


class Endpoint(BaseModel):
    name: str
    base_url: str
    api_key: str | None = None


# ------------------------------------------------------------------ status
def _register_status_routes(r, mc, hw_fn, prov, annotate):
    @r.get("/hardware")
    async def hardware():
        return await xcall(hw_fn)

    @r.get("/providers")
    async def providers():
        out = []
        for pid in mc.provider_ids():
            p = mc.provider(pid)
            out.append({"id": pid, "kind": getattr(p, "kind", "ollama"), "health": await A(p).health()})
        return {"providers": out}

    @r.get("/installed")
    async def installed(provider: str = "ollama"):
        p = prov(provider)
        rows = await annotate(provider)
        return {"provider": provider, "health": await A(p).health(), "models": rows}


# ----------------------------------------------------------------- catalog
def _register_catalog_routes(r, catalog, hw_fn, http, reclaim_mb, installed_names):
    @r.get("/catalog")
    async def catalog_list(q: str = "", kind: str | None = None, fits_only: bool = False):
        rows = await A(catalog).entries(await xcall(hw_fn), await installed_names(), q=q, kind=kind, fits_only=fits_only, reclaim_mb=await reclaim_mb())
        return {"models": rows}

    @r.get("/hf/search")
    async def hf_search_ep(q: str = ""):
        try:
            return {"results": await hf_search(q, http)}
        except CatalogError as e:
            raise HTTPException(502, str(e)) from e

    @r.get("/hf/files")
    async def hf_files_ep(repo: str):
        try:
            files = await hf_files(repo, http)
        except CatalogError as e:
            raise HTTPException(400 if "must look like" in str(e) else 502, str(e)) from e
        hw, have, reclaim = await xcall(hw_fn), await installed_names(), await reclaim_mb()
        for f in files:
            f["fit"] = estimate_fit(f["size_bytes"], hw, reclaim_mb=reclaim)
            f["installed"] = f["tag"] in have
        return {"files": files}


# --------------------------------------------------------------- downloads
def _register_download_routes(r, jobs, mc, prov):
    @r.post("/pull")
    async def pull(body: Pull):
        prov(body.provider)
        try:
            return await A(jobs).start(body.model, body.provider)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.get("/jobs")
    async def jobs_list():
        return {"jobs": await A(jobs).list()}

    @r.get("/jobs/{jid}")
    async def job(jid: str):
        j = await A(jobs).get(jid)
        if not j:
            raise HTTPException(404, "job not found")
        return j

    @r.post("/jobs/{jid}/cancel")
    async def cancel(jid: str):
        if not await A(jobs).get(jid):
            raise HTTPException(404, "job not found")
        return {"cancelled": await A(jobs).cancel(jid)}

    @r.delete("/installed", status_code=204)
    async def delete(model: str, provider: str = "ollama", force: bool = False):
        p = prov(provider)
        used = await A(mc).roles_using(provider, model)
        if used and not force:
            raise HTTPException(409, f"Model is used by roles: {', '.join(used)}. Delete anyway with force.")
        try:
            await A(p).delete(model)
        except ProviderError as e:
            raise HTTPException(404 if "404" in str(e) else 502, str(e)) from e
        for role in used:
            await A(mc).reset_role(role)
        return Response(status_code=204)

    @r.post("/unload")
    async def unload(body: ModelRef):
        try:
            await A(prov(body.provider)).unload(body.model)
        except ProviderError as e:
            raise HTTPException(502, str(e)) from e
        return {"ok": True}


# ------------------------------------------------------------------- roles
def _register_role_routes(r, mc, annotate):
    @r.get("/roles")
    async def roles():
        try:
            rows = await annotate("ollama")
        except HTTPException:
            rows = []
        current = await A(mc).roles()
        out = []
        for k, d in ROLES.items():
            rec = recommend_for_role(k, rows)
            if rec and current[k]["provider"] == "ollama" and mc.same_model(rec["model"], current[k]["model"]):
                rec = {**rec, "model": current[k]["model"]}  # 'x' and 'x:latest' are the same model: show as current
            out.append({"role": k, "description": d, **current[k], "recommended": rec})
        return {"providers": mc.provider_ids(), "roles": out, "default": await A(mc).default_local()}

    @r.put("/roles")
    async def set_role(body: RoleSet):
        if body.role not in ROLES:
            raise HTTPException(400, f"unknown role: {body.role}")
        if body.provider not in mc.provider_ids():
            raise HTTPException(400, f"unknown provider: {body.provider}")
        try:
            names = [m.name for m in await A(mc.provider(body.provider)).list_models()]
        except ProviderError as e:
            raise HTTPException(502, str(e)) from e
        model = body.model
        if model not in names and f"{model}:latest" in names:
            model = f"{model}:latest"
        if model not in names:
            raise HTTPException(400, f"model not installed on {body.provider}: {body.model}")
        await A(mc).set_role(body.role, body.provider, model)
        return {"roles": await A(mc).roles()}

    @r.put("/default-local")
    async def set_default_local(body: DefaultLocalSet):
        """Simple settings: one local model for all jobs (embeddings and vision keep their own)."""
        try:
            names = [m.name for m in await A(mc.provider(body.provider)).list_models()]
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except ProviderError as e:
            raise HTTPException(502, str(e)) from e
        model = body.model
        if model not in names and f"{model}:latest" in names:
            model = f"{model}:latest"
        if model not in names:
            raise HTTPException(400, f"model not installed on {body.provider}: {body.model}")
        try:
            await A(mc).set_default_local(body.provider, model)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"default": await A(mc).default_local(), "roles": await A(mc).roles()}

    @r.post("/roles/{role}/reset")
    async def reset_role(role: str):
        if role not in ROLES:
            raise HTTPException(400, f"unknown role: {role}")
        await A(mc).reset_role(role)
        return {"roles": await A(mc).roles()}


# ----------------------------------------------------------- runtime mode
class RuntimeSet(BaseModel):
    mode: str


def _register_runtime_routes(r, mc, store):
    """The one global "where do models run" switch (runtime_mode.py). Features never pick an engine themselves."""
    def view():
        cur = get_mode(store)
        return {"mode": cur, "modes": [{"id": k, **v} for k, v in MODES.items()],
                "embeddings": mc.roles()["embeddings"]}

    @r.get("/runtime")
    async def runtime():
        return await xcall(view)

    @r.put("/runtime")
    async def set_runtime(body: RuntimeSet):
        try:
            await xcall(set_mode, store, body.mode)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return await xcall(view)


# -------------------------------------------------------------------- test
def _register_test_routes(r, prov):
    @r.post("/test")
    async def test(body: ModelRef):
        return await run_model_test(prov(body.provider), body.model)


# --------------------------------------------------------------- endpoints
def _register_endpoint_routes(r, mc, prov):
    @r.get("/endpoints")
    async def endpoints():
        return {"endpoints": await A(mc).endpoints()}

    @r.post("/endpoints")
    async def add_endpoint(body: Endpoint):
        try:
            await A(mc).add_endpoint(body.name, body.base_url, body.api_key)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"endpoints": await A(mc).endpoints()}

    @r.delete("/endpoints/{name}")
    async def remove_endpoint(name: str):
        await A(mc).remove_endpoint(name)
        return {"endpoints": await A(mc).endpoints()}

    @r.post("/endpoints/{name}/test")
    async def test_endpoint(name: str):
        p = prov(name)
        health = await A(p).health()
        try:
            names = [m.name for m in await A(p).list_models()]
        except ProviderError:
            names = []
        return {"health": health, "models": names}


# ------------------------------------------------- direct engine (llama.cpp, no Ollama)
def _register_local_engine_routes(r, jobs, rt, hw_fn, reclaim_mb):
    @r.get("/local/status")
    async def local_status():
        x = rt()
        return {"runtime": await A(x.installer).status(), "server": await A(x.server).status(), "models_dir": str(x.models.dir),
                "hardware": await xcall(hw_fn)}

    @r.get("/local/runtime/plan")
    async def local_plan():
        try:
            plan = await A(rt().installer).plan()
        except RuntimeError as e:
            raise HTTPException(502, str(e)) from e
        hw = await xcall(hw_fn)
        g = hw.get("gpu")
        return {**plan, "hardware": {"gpu": g["name"] if g else None, "cuda_version": hw.get("cuda_version")}}

    @r.post("/local/runtime/install")
    async def local_install(body: LocalInstall):
        if not _VARIANT.match(body.variant or ""):
            raise HTTPException(400, f"invalid runtime variant: {body.variant!r}")
        return await A(jobs).start(f"runtime:{body.variant}", "local")

    @r.get("/local/models")
    async def local_models():
        x = rt()
        hw = await xcall(hw_fn)
        running = (await A(x.server).status()).get("model")
        reclaim = await reclaim_mb()
        rows = []
        for m in await A(x.models).list():
            held = int(m["size_bytes"] * 1.2) // (1024 * 1024) if m["name"] == running else 0   # freed when swapped out
            rows.append({**m, "loaded": m["name"] == running,
                         "fit": estimate_fit(m["size_bytes"], hw, reclaim_mb=reclaim + held)})
        have = {m["name"] for m in rows}
        ollama = [{"name": m["name"], "size_bytes": m["size_bytes"], "imported": LocalModels.import_name(m["name"]) in have}
                  for m in await A(x.models).ollama_models()]
        return {"models": rows, "ollama": ollama}

    @r.post("/local/import")
    async def local_import(body: LocalImport):
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$", body.name or "") or ".." in body.name:
            raise HTTPException(400, f"invalid model name: {body.name!r}")
        return await A(jobs).start(f"ollama-import:{body.name}", "local")

    @r.post("/local/download")
    async def local_download(body: LocalDownload):
        if not _HF_TAG.match(body.tag or ""):
            raise HTTPException(400, "expected hf.co/<owner>/<repo>:<quant>")
        return await A(jobs).start(body.tag, "local")

    @r.get("/local/server")
    async def local_server():
        return await A(rt().server).status()

    @r.post("/local/server/start")
    async def local_server_start(body: ServerStart):
        if not 512 <= body.ctx <= 131072:
            raise HTTPException(400, "ctx must be between 512 and 131072")
        try:
            await A(rt().server).start(body.model, body.ctx)
        except FileNotFoundError as e:
            raise HTTPException(404, f"model file not found: {e}") from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except RuntimeError as e:
            raise HTTPException(409 if "not installed" in str(e) else 502, str(e)) from e
        return await A(rt().server).status()

    @r.post("/local/server/stop")
    async def local_server_stop():
        await A(rt().server).stop()
        return await A(rt().server).status()


def make_models_api(store, cfg, mc, jobs, catalog: Catalog, hw_fn=detect_hardware, http=None, local=None) -> APIRouter:
    r = APIRouter(prefix="/api/models")
    caps_cache: dict = {}

    def rt():
        return local or get_local_runtime(cfg)

    def prov(pid):
        if pid not in mc.provider_ids():
            raise HTTPException(404, f"unknown provider: {pid}")
        return mc.provider(pid)

    async def annotate(pid):
        """Installed models of one provider, each with capabilities, fit (measured if loaded) and roles."""
        p = prov(pid)
        try:
            models = await A(p).list_models()
        except ProviderError as e:
            raise HTTPException(502, str(e)) from e
        hw = await xcall(hw_fn)
        reclaim = sum(m.size_vram for m in models) // (1024 * 1024)
        rows = []
        for m in models:
            key = (pid, m.name, m.size_bytes)
            if key not in caps_cache:
                try:
                    caps_cache[key] = (await A(p).show(m.name))["capabilities"]
                except Exception:  # noqa: BLE001 - capability info is optional
                    caps_cache[key] = []
            caps = [c for c in caps_cache[key] if not (c == "thinking" and "instruct" in m.name.lower())]
            fit = measured_fit(m.size_vram, m.loaded_size) or estimate_fit(m.size_bytes, hw, reclaim_mb=reclaim)
            rows.append({"name": m.name, "provider": pid, "size_bytes": m.size_bytes, "params": m.params,
                         "quant": m.quant, "family": m.family, "loaded": m.loaded, "capabilities": caps,
                         "fit": fit, "roles": await A(mc).roles_using(pid, m.name)})
        return rows

    async def reclaim_mb():
        """VRAM held by models Ollama would swap out to make room for a new one."""
        try:
            return sum(m.get("size_vram", 0) for m in await A(mc.provider("ollama")).ps()) // (1024 * 1024)
        except Exception:  # noqa: BLE001 - fit is an estimate; never fail the page for it
            return 0

    async def installed_names():
        try:
            return {m.name for m in await A(mc.provider("ollama")).list_models()}
        except ProviderError:
            return set()

    _register_status_routes(r, mc, hw_fn, prov, annotate)
    _register_catalog_routes(r, catalog, hw_fn, http, reclaim_mb, installed_names)
    _register_download_routes(r, jobs, mc, prov)
    _register_role_routes(r, mc, annotate)
    _register_runtime_routes(r, mc, store)
    _register_test_routes(r, prov)
    _register_endpoint_routes(r, mc, prov)
    _register_local_engine_routes(r, jobs, rt, hw_fn, reclaim_mb)
    return r
