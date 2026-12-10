import hashlib
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.catalog import Catalog
from kai.config import Config
from kai.downloads import JobManager
from kai.local_models import LocalModels
from kai.local_provider import LocalProvider, LocalRuntime
from kai.model_config import ModelConfig
from kai.models_api import make_models_api
from kai.store import Store

GB = 1_000_000_000
HW = {"gpu": {"name": "RTX 3060", "vram_total_mb": 6144, "vram_used_mb": 700, "vram_free_mb": 5444}, "cuda_version": 13.1,
      "ram_total_gb": 31.3, "ram_free_gb": 18.0, "cpu_threads": 16}
CFG = Config(local_model="qwen3:4b-instruct", embed_model="nomic-embed-text")
BLOB = b"GGUF" + bytes(range(100)) * 30


class FakeInstaller:
    def __init__(self):
        self.installed, self.installs = False, []

    def status(self):
        if not self.installed:
            return {"installed": False, "tag": None, "variant": None, "path": None, "binary": None}
        return {"installed": True, "tag": "b1", "variant": "cuda-12.4", "path": "rt", "binary": "rt/llama-server.exe"}

    def plan(self):
        if getattr(self, "down", False):
            raise RuntimeError("cannot reach GitHub: offline")
        return {"tag": "b1", "source": "https://github.com/ggml-org/llama.cpp/releases/download/",
                "variants": [{"variant": "cuda-12.4", "recommended": True, "reason": "fast", "available": True,
                              "total_bytes": 646_000_000, "assets": [], "error": None}]}

    def install(self, variant):
        if variant == "cuda-13.4":
            raise RuntimeError("llama-b1-bin-win-cuda-13.4-x64.zip is not part of release b1")
        self.installs.append(variant)
        self.installed = True
        yield {"status": "success"}


class FakeServer:
    def __init__(self, installer):
        self.installer, self.model, self.stopped = installer, None, 0

    def status(self):
        return {"running": bool(self.model), "model": self.model, "port": 18080 if self.model else None,
                "pid": 1 if self.model else None, "ctx": 8192 if self.model else None,
                "base_url": "http://127.0.0.1:18080" if self.model else None, "log_tail": ["loaded"]}

    def start(self, model, ctx=8192, ngl=99, timeout=180):
        if not self.installer.installed:
            raise RuntimeError("the llama.cpp runtime is not installed: install it first")
        self.model = model
        self.ctx = ctx
        return "http://127.0.0.1:18080"

    def stop(self, grace=10.0):
        self.stopped += 1
        self.model = None


def make_ollama(tmp_path):
    root = tmp_path / "ollama"
    (root / "blobs").mkdir(parents=True)
    digest = "sha256:" + hashlib.sha256(BLOB).hexdigest()
    (root / "blobs" / digest.replace(":", "-")).write_bytes(BLOB)
    man = root / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "4b-instruct"
    man.parent.mkdir(parents=True)
    man.write_text(json.dumps({"layers": [{"mediaType": "application/vnd.ollama.image.model", "digest": digest, "size": len(BLOB)}]}))
    return root


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "k.db")
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "b.gguf").write_bytes(b"y" * 3_000_000_000 if False else b"y" * 100)
    models = LocalModels(tmp_path / "models", ollama_dir=make_ollama(tmp_path))
    installer = FakeInstaller()
    server = FakeServer(installer)
    rt = LocalRuntime(models, installer, server)
    prov = LocalProvider(models, server, installer, client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    mc = ModelConfig(st, CFG, provider_factory=lambda pid: prov)
    jobs = JobManager(lambda pid: prov)
    cat = Catalog(st, client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    app = FastAPI()
    app.include_router(make_models_api(st, CFG, mc, jobs, cat, hw_fn=lambda: HW, local=rt))
    with TestClient(app) as c:   # one persistent loop: download jobs are loop-bound tasks
        yield c, rt, jobs, st, mc


def wait(jobs, jid):
    assert jobs.wait(jid, 5)
    return jobs.get(jid)


def test_status_before_anything_is_installed(env, tmp_path):
    c, *_ = env
    d = c.get("/api/models/local/status").json()
    assert d["runtime"]["installed"] is False and d["server"]["running"] is False
    assert d["models_dir"].endswith("models") and d["hardware"]["cuda_version"] == 13.1


def test_runtime_plan_passthrough_and_github_failure(env):
    c, rt, *_ = env
    d = c.get("/api/models/local/runtime/plan").json()
    assert d["tag"] == "b1" and d["variants"][0]["recommended"] is True and d["hardware"]["gpu"] == "RTX 3060"
    rt.installer.down = True
    r = c.get("/api/models/local/runtime/plan")
    assert r.status_code == 502 and "GitHub" in r.json()["detail"]


def test_install_runtime_runs_as_a_job(env):
    c, rt, jobs, *_ = env
    r = c.post("/api/models/local/runtime/install", json={"variant": "cuda-12.4"})
    assert r.status_code == 200
    j = wait(jobs, r.json()["id"])
    assert j["status"] == "done" and j["model"] == "runtime:cuda-12.4" and j["provider"] == "local"
    assert rt.installer.installs == ["cuda-12.4"] and c.get("/api/models/local/status").json()["runtime"]["installed"] is True


def test_install_failure_is_reported_on_the_job(env):
    c, _, jobs, *_ = env
    j = wait(jobs, c.post("/api/models/local/runtime/install", json={"variant": "cuda-13.4"}).json()["id"])
    assert j["status"] == "error" and "not part of release" in j["error"]


@pytest.mark.parametrize("bad", ["", "../x", "cuda 12", "a;b", "x" * 60])
def test_install_rejects_bad_variants(env, bad):
    assert env[0].post("/api/models/local/runtime/install", json={"variant": bad}).status_code == 400


def test_local_models_listing_with_fit_and_importable_ollama_models(env):
    c, *_ = env
    d = c.get("/api/models/local/models").json()
    assert [m["name"] for m in d["models"]] == ["b.gguf"] and d["models"][0]["fit"]["verdict"] == "gpu"
    imp = d["ollama"]
    assert imp == [{"name": "qwen3:4b-instruct", "size_bytes": len(BLOB), "imported": False}]


def test_import_ollama_model_job_then_it_is_listed_and_marked_imported(env):
    c, _, jobs, *_ = env
    r = c.post("/api/models/local/import", json={"name": "qwen3:4b-instruct"})
    j = wait(jobs, r.json()["id"])
    assert j["status"] == "done" and j["model"] == "ollama-import:qwen3:4b-instruct"
    d = c.get("/api/models/local/models").json()
    assert "qwen3-4b-instruct.gguf" in [m["name"] for m in d["models"]] and d["ollama"][0]["imported"] is True


def test_import_unknown_and_bad_names(env):
    c, _, jobs, *_ = env
    j = wait(jobs, c.post("/api/models/local/import", json={"name": "nope:1b"}).json()["id"])
    assert j["status"] == "error" and "not found" in j["error"]
    assert c.post("/api/models/local/import", json={"name": "../../etc"}).status_code == 400


def test_download_validates_the_hugging_face_tag_and_starts_a_local_job(env):
    c, rt, jobs, *_ = env
    assert c.post("/api/models/local/download", json={"tag": "https://evil.example/x.gguf"}).status_code == 400
    assert c.post("/api/models/local/download", json={"tag": "qwen3:4b"}).status_code == 400
    rt.models.download_hf = lambda tag: iter([{"status": "success"}])
    j = wait(jobs, c.post("/api/models/local/download", json={"tag": "hf.co/u/m-GGUF:Q4_K_M"}).json()["id"])
    assert j["status"] == "done" and j["provider"] == "local"


def test_server_start_stop_and_status(env):
    c, rt, *_ = env
    rt.installer.installed = True
    r = c.post("/api/models/local/server/start", json={"model": "b.gguf", "ctx": 4096})
    assert r.status_code == 200 and r.json()["running"] is True and r.json()["model"] == "b.gguf"
    assert rt.server.ctx == 4096
    assert c.get("/api/models/local/server").json()["log_tail"] == ["loaded"]
    assert c.post("/api/models/local/server/stop").json()["running"] is False


def test_server_start_errors_are_actionable(env):
    c, rt, *_ = env
    r = c.post("/api/models/local/server/start", json={"model": "b.gguf"})
    assert r.status_code == 409 and "not installed" in r.json()["detail"]
    rt.installer.installed = True
    rt.server.start = lambda model, ctx=8192, **k: (_ for _ in ()).throw(FileNotFoundError(model))
    assert c.post("/api/models/local/server/start", json={"model": "gone.gguf"}).status_code == 404
    rt.server.start = lambda model, ctx=8192, **k: (_ for _ in ()).throw(ValueError("bad name"))
    assert c.post("/api/models/local/server/start", json={"model": "../x"}).status_code == 400


@pytest.mark.parametrize("ctx", [0, 100, 10_000_000])
def test_server_start_bounds_the_context_size(env, ctx):
    env[1].installer.installed = True
    assert env[0].post("/api/models/local/server/start", json={"model": "b.gguf", "ctx": ctx}).status_code == 400


def test_existing_generic_endpoints_work_for_the_local_provider(env):
    c, rt, jobs, st, mc = env
    d = c.get("/api/models/installed", params={"provider": "local"}).json()
    assert d["provider"] == "local" and [m["name"] for m in d["models"]] == ["b.gguf"]
    assert c.put("/api/models/roles", json={"role": "chat", "provider": "local", "model": "b.gguf"}).status_code == 200
    assert mc.roles()["chat"] == {"provider": "local", "model": "b.gguf"}
    assert c.delete("/api/models/installed", params={"model": "b.gguf", "provider": "local"}).status_code == 409   # used by a role
    assert c.delete("/api/models/installed", params={"model": "b.gguf", "provider": "local", "force": "true"}).status_code == 204
    assert not (rt.models.dir / "b.gguf").exists()


def test_generic_pull_endpoint_accepts_local_sources(env):
    c, rt, jobs, *_ = env
    j = wait(jobs, c.post("/api/models/pull", json={"model": "runtime:cuda-12.4", "provider": "local"}).json()["id"])
    assert j["status"] == "done"
