
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.catalog import Catalog
from kai.config import Config
from kai.downloads import JobManager
from kai.model_config import ModelConfig
from kai.models_api import make_models_api
from kai.providers import ModelInfo, ProviderError
from kai.store import Store

GB = 1_000_000_000
HW = {"gpu": {"name": "RTX 3060", "vram_total_mb": 6144, "vram_used_mb": 700, "vram_free_mb": 5444},
      "ram_total_gb": 31.3, "ram_free_gb": 18.0, "cpu_threads": 16}
CFG = Config(local_model="qwen3:4b-instruct", embed_model="nomic-embed-text")


class FakeOllama:
    id = "ollama"

    def __init__(self):
        self.models = [
            ModelInfo("qwen3:4b-instruct", int(2.5 * GB), "4.0B", "Q4_K_M", "qwen3", loaded=True,
                      size_vram=int(3.9 * GB), loaded_size=int(3.9 * GB)),
            ModelInfo("gemma4:12b", int(7.6 * GB), "11.9B", "Q4_K_M", "gemma4"),
            ModelInfo("nomic-embed-text:latest", int(0.27 * GB), "137M", "F16", "nomic-bert")]
        self.caps = {"qwen3:4b-instruct": ["completion", "tools", "thinking"], "gemma4:12b": ["completion", "tools", "thinking", "vision"],
                     "nomic-embed-text:latest": ["embedding"]}
        self.deleted, self.unloaded, self.down = [], [], False

    def health(self):
        return {"ok": not self.down, "detail": "Ollama 0.34.4"}

    def list_models(self):
        if self.down:
            raise ProviderError("cannot list models: refused")
        return list(self.models)

    def show(self, model):
        return {"capabilities": self.caps.get(model, []), "details": {}, "context_length": 8192}

    def ps(self):
        return [{"name": m.name, "size": m.loaded_size, "size_vram": m.size_vram} for m in self.models if m.loaded]

    def pull(self, model):
        yield {"status": "pulling manifest"}
        yield {"status": "pulling a", "digest": "sha256:a", "total": 100, "completed": 100}
        yield {"status": "success"}

    def delete(self, model):
        if model not in [m.name for m in self.models]:
            raise ProviderError("delete failed: HTTP 404 not found")
        self.deleted.append(model)
        self.models = [m for m in self.models if m.name != model]

    def unload(self, model):
        self.unloaded.append(model)

    def chat_raw(self, model, messages, options=None, tools=None):
        user = messages[-1]["content"]
        if tools:
            msg = {"content": "", "tool_calls": [{"function": {"name": "get_weather"}}]}
        elif "pong" in user:
            msg = {"content": "pong"}
        elif "JSON" in user:
            msg = {"content": '{"ok": true, "n": 3}'}
        else:
            msg = {"content": "1, 2, 3"}
        return {"message": msg, "eval_count": 60, "eval_duration": 1_000_000_000}


class Registry:
    def __call__(self, req):
        path = req.url.path
        if "/manifests/" in path:
            name, tag = path.split("/v2/library/")[1].split("/manifests/")
            sizes = {"qwen3:4b-instruct": 2.5, "gemma4:12b": 7.6, "qwen3:14b": 9.3}
            key = f"{name}:{tag}"
            if key not in sizes:
                return httpx.Response(404)
            return httpx.Response(200, json={"config": {"digest": "sha256:c", "size": 100},
                                             "layers": [{"size": int(sizes[key] * GB) - 100}]})
        if "/blobs/" in path:
            return httpx.Response(200, json={"model_type": "4.0B", "file_type": "Q4_K_M"})
        return httpx.Response(404)


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "k.db")
    fake = FakeOllama()
    mc = ModelConfig(st, CFG, provider_factory=lambda pid: fake if pid == "ollama" else _ep(pid))
    jobs = JobManager(lambda pid: fake)
    cat = Catalog(st, client=httpx.Client(transport=httpx.MockTransport(Registry())))
    def hf_handler(req):
        if req.url.path == "/api/models":
            return httpx.Response(200, json=[{"id": "unsloth/Qwen3.5-4B-GGUF", "downloads": 9, "likes": 1, "tags": ["gguf"]}])
        return httpx.Response(200, json=[{"type": "file", "path": "m-Q4_K_M.gguf", "size": int(2.7 * GB)},
                                         {"type": "file", "path": "m-Q8_0.gguf", "size": int(4.5 * GB)}])
    app = FastAPI()
    app.include_router(make_models_api(st, CFG, mc, jobs, cat, hw_fn=lambda: HW,
                                       http=httpx.Client(transport=httpx.MockTransport(hf_handler))))
    with TestClient(app) as c:   # one persistent loop: download jobs are loop-bound tasks
        yield c, fake, st, mc, jobs


class FakeEndpoint:
    id = "srv"

    def health(self):
        return {"ok": True, "detail": "srv reachable"}

    def list_models(self):
        return [ModelInfo("llama-3.2-3b", provider="srv")]

    def chat_raw(self, *a, **k):
        return {"message": {"content": "pong"}}


def _ep(pid):
    return FakeEndpoint()


def wait_job(jobs, jid):
    assert jobs.wait(jid, 5)
    return jobs.get(jid)


def test_hardware(env):
    c, *_ = env
    assert c.get("/api/models/hardware").json()["gpu"]["name"] == "RTX 3060"


def test_installed_has_fit_capabilities_roles_and_measured_split(env):
    c, *_ = env
    d = c.get("/api/models/installed").json()
    by = {m["name"]: m for m in d["models"]}
    assert d["health"]["ok"] is True and d["provider"] == "ollama"
    q = by["qwen3:4b-instruct"]
    assert q["fit"]["verdict"] == "gpu" and q["fit"]["measured"] is True and q["loaded"] is True
    assert q["capabilities"] == ["completion", "tools"]   # Ollama says "thinking", but instruct does not think
    assert set(q["roles"]) >= {"router", "chat", "summary"}
    g = by["gemma4:12b"]
    assert g["fit"]["verdict"] == "partial" and g["fit"]["measured"] is False and g["roles"] == []
    assert "thinking" in g["capabilities"] and g["params"] == "11.9B" and g["quant"] == "Q4_K_M"
    assert by["nomic-embed-text:latest"]["roles"] == ["embeddings"]


def test_installed_provider_down_gives_502(env):
    c, fake, *_ = env
    fake.down = True
    r = c.get("/api/models/installed")
    assert r.status_code == 502 and "refused" in r.json()["detail"]


def test_installed_unknown_provider_404(env):
    assert env[0].get("/api/models/installed", params={"provider": "ghost"}).status_code == 404


def test_catalog_marks_installed_and_filters(env):
    c, *_ = env
    d = c.get("/api/models/catalog", params={"q": "qwen3:4b"}).json()
    ids = [m["id"] for m in d["models"]]
    assert "qwen3:4b-instruct" in ids
    row = next(m for m in d["models"] if m["id"] == "qwen3:4b-instruct")
    assert row["installed"] is True and row["fit"]["verdict"] == "gpu" and row["size_bytes"] == int(2.5 * GB)
    only = c.get("/api/models/catalog", params={"fits_only": "true", "q": "gemma4"}).json()["models"]
    assert all(m["fit"]["verdict"] == "gpu" for m in only)


def test_hf_search_and_files_with_fit(env):
    c, *_ = env
    r = c.get("/api/models/hf/search", params={"q": "qwen"}).json()["results"]
    assert r[0]["repo"] == "unsloth/Qwen3.5-4B-GGUF"
    f = c.get("/api/models/hf/files", params={"repo": "unsloth/Qwen3.5-4B-GGUF"}).json()["files"]
    assert [x["quant"] for x in f] == ["Q4_K_M", "Q8_0"]
    assert f[0]["tag"] == "hf.co/unsloth/Qwen3.5-4B-GGUF:Q4_K_M" and f[0]["fit"]["verdict"] == "gpu"
    assert c.get("/api/models/hf/files", params={"repo": "../etc"}).status_code == 400


def test_pull_job_lifecycle(env):
    c, fake, st, mc, jobs = env
    r = c.post("/api/models/pull", json={"model": "qwen3:0.6b"})
    assert r.status_code == 200
    jid = r.json()["id"]
    assert wait_job(jobs, jid)["status"] == "done"
    assert c.get(f"/api/models/jobs/{jid}").json()["pct"] == 100
    assert [j["id"] for j in c.get("/api/models/jobs").json()["jobs"]] == [jid]
    assert c.get("/api/models/jobs/nope").status_code == 404
    assert c.post(f"/api/models/jobs/{jid}/cancel").json() == {"cancelled": False}


def test_pull_rejects_bad_names(env):
    c, *_ = env
    assert c.post("/api/models/pull", json={"model": "x; rm -rf /"}).status_code == 400
    assert c.post("/api/models/pull", json={"model": ""}).status_code == 400


def test_delete_unused_model_204_and_missing_404(env):
    c, fake, *_ = env
    assert c.delete("/api/models/installed", params={"model": "gemma4:12b"}).status_code == 204
    assert fake.deleted == ["gemma4:12b"]
    assert c.delete("/api/models/installed", params={"model": "gemma4:12b"}).status_code == 404


def test_delete_model_used_by_role_needs_force_and_resets_roles(env):
    c, fake, st, mc, _ = env
    mc.set_role("chat", "ollama", "gemma4:12b")
    r = c.delete("/api/models/installed", params={"model": "gemma4:12b"})
    assert r.status_code == 409 and "chat" in r.json()["detail"] and fake.deleted == []
    assert c.delete("/api/models/installed", params={"model": "gemma4:12b", "force": "true"}).status_code == 204
    assert mc.roles()["chat"]["model"] == "qwen3:4b-instruct"   # role fell back to the default


def test_unload(env):
    c, fake, *_ = env
    assert c.post("/api/models/unload", json={"model": "qwen3:4b-instruct"}).status_code == 200
    assert fake.unloaded == ["qwen3:4b-instruct"]


def test_roles_listing_with_recommendations(env):
    c, *_ = env
    d = c.get("/api/models/roles").json()
    roles = {r["role"]: r for r in d["roles"]}
    assert set(roles) == {"router", "chat", "search", "task_qa", "soft_step", "summary", "embeddings",
                          "agent_step", "vision"}
    assert roles["router"]["model"] == "qwen3:4b-instruct" and roles["router"]["description"]
    assert roles["router"]["recommended"]["model"] == "qwen3:4b-instruct"
    assert roles["embeddings"]["recommended"]["model"] == "nomic-embed-text"   # same model as the current choice ("nomic-embed-text:latest")
    assert "ollama" in d["providers"]


def test_set_role_applies_and_validates(env):
    c, _, st, mc, _ = env
    r = c.put("/api/models/roles", json={"role": "summary", "provider": "ollama", "model": "gemma4:12b"})
    assert r.status_code == 200 and mc.roles()["summary"]["model"] == "gemma4:12b"
    bad = [{"role": "nope", "provider": "ollama", "model": "gemma4:12b"},
           {"role": "chat", "provider": "ghost", "model": "x"},
           {"role": "chat", "provider": "ollama", "model": "not-installed:1b"}]
    for b in bad:
        assert c.put("/api/models/roles", json=b).status_code == 400, b


def test_reset_role(env):
    c, _, st, mc, _ = env
    mc.set_role("chat", "ollama", "gemma4:12b")
    assert c.post("/api/models/roles/chat/reset").status_code == 200
    assert mc.roles()["chat"]["model"] == "qwen3:4b-instruct"
    assert c.post("/api/models/roles/nope/reset").status_code == 400


def test_model_test_endpoint(env):
    c, *_ = env
    r = c.post("/api/models/test", json={"model": "qwen3:4b-instruct"}).json()
    assert r["ok"] is True and r["tokens_per_s"] == 60.0 and r["tool_calling"] == "yes" and r["json_ok"] is True


def test_endpoints_crud_never_returns_key(env):
    c, _, st, mc, _ = env
    r = c.post("/api/models/endpoints", json={"name": "srv", "base_url": "http://127.0.0.1:8080/v1", "api_key": "sekret"})
    assert r.status_code == 200 and "sekret" not in r.text
    assert r.json()["endpoints"] == [{"name": "srv", "base_url": "http://127.0.0.1:8080/v1", "has_key": True}]
    assert "sekret" not in c.get("/api/models/endpoints").text
    t = c.post("/api/models/endpoints/srv/test").json()
    assert t["health"]["ok"] is True and t["models"] == ["llama-3.2-3b"]
    # an endpoint's models can be assigned to a role
    assert c.put("/api/models/roles", json={"role": "chat", "provider": "srv", "model": "llama-3.2-3b"}).status_code == 200
    assert c.delete("/api/models/endpoints/srv").status_code == 200
    assert mc.roles()["chat"]["provider"] == "ollama"


def test_endpoint_validation(env):
    c, *_ = env
    assert c.post("/api/models/endpoints", json={"name": "ollama", "base_url": "http://x/v1"}).status_code == 400
    assert c.post("/api/models/endpoints", json={"name": "ok", "base_url": "ftp://x"}).status_code == 400


def test_providers_list_with_health(env):
    c, *_ = env
    d = c.get("/api/models/providers").json()["providers"]
    assert d[0]["id"] == "ollama" and d[0]["health"]["ok"] is True


def test_catalog_and_hf_fit_count_vram_held_by_the_loaded_model(env, monkeypatch):
    """A 3.9 GB model is loaded and only ~1.2 GB VRAM is free. Ollama would swap it out for a new model,
    so tiny models must NOT be reported as spilling to CPU (real bug seen on the RTX 3060)."""
    c, *_ = env
    monkeypatch.setitem(HW["gpu"], "vram_free_mb", 1200)
    rows = {m["id"]: m for m in c.get("/api/models/catalog", params={"q": "qwen3:4b-instruct"}).json()["models"]}
    assert rows["qwen3:4b-instruct"]["fit"]["verdict"] == "gpu"
    files = c.get("/api/models/hf/files", params={"repo": "unsloth/Qwen3.5-4B-GGUF"}).json()["files"]
    assert files[0]["fit"]["verdict"] == "gpu"


def test_runtime_mode_endpoint(env):
    c, fake, st, mc, jobs = env
    r = c.get("/api/models/runtime").json()
    assert r["mode"] == "hybrid" and {m["id"] for m in r["modes"]} == {"hybrid", "claude_only", "local_only"}
    assert r["embeddings"]["model"]
    r = c.put("/api/models/runtime", json={"mode": "claude_only"}).json()
    assert r["mode"] == "claude_only" and st.get_setting("runtime.mode") == "claude_only"
    assert c.put("/api/models/runtime", json={"mode": "nope"}).status_code == 400


def test_default_local_sets_one_model_for_all_jobs(env):
    c, _, st, mc, _ = env
    mc.set_role("chat", "ollama", "qwen3:4b-instruct")
    r = c.put("/api/models/default-local", json={"provider": "ollama", "model": "gemma4:12b"})
    assert r.status_code == 200 and r.json()["default"]["model"] == "gemma4:12b"
    roles = mc.roles()
    assert roles["chat"]["model"] == roles["router"]["model"] == "gemma4:12b"
    assert roles["embeddings"]["model"] == "nomic-embed-text"
    assert c.get("/api/models/roles").json()["default"]["model"] == "gemma4:12b"
    for b in ({"provider": "ollama", "model": "not-installed:1b"}, {"provider": "ghost", "model": "x"}):
        assert c.put("/api/models/default-local", json=b).status_code == 400, b
