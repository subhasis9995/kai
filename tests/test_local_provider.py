import json

import httpx
import pytest

from kai.config import Config
from kai.local_models import LocalModels
from kai.local_provider import LocalProvider, get_local_runtime
from kai.model_config import ModelConfig
from kai.model_test import run_model_test
from kai.providers import OpenAICompatProvider, ProviderError
from kai.store import Store

BASE = "http://127.0.0.1:18080"


class FakeServer:
    def __init__(self, running_model=None, fail=None):
        self.running_model, self.fail, self.ensured, self.stopped = running_model, fail, [], 0

    async def ensure(self, model, ctx=None):
        if self.fail:
            raise RuntimeError(self.fail)
        self.ensured.append((model, ctx))
        self.running_model = model
        return BASE

    async def status(self):
        return {"running": bool(self.running_model), "model": self.running_model}

    async def stop(self, grace=10.0):
        self.stopped += 1
        self.running_model = None


class FakeInstaller:
    def __init__(self, installed=True):
        self.installed, self.installs = installed, []

    def status(self):
        return {"installed": self.installed, "tag": "b11160", "variant": "cuda-12.4", "path": "x", "binary": "x/llama-server.exe"}

    def install(self, variant):
        self.installs.append(variant)
        async def gen():
            yield {"status": "extracting"}
            yield {"status": "success"}
        return gen()


async def collect(agen):
    return [x async for x in agen]


def make(tmp_path, installed=True, server=None, handler=None):
    (tmp_path / "models").mkdir(parents=True, exist_ok=True)
    (tmp_path / "models" / "Qwen3-4B-Q4_K_M.gguf").write_bytes(b"x" * 2500)
    (tmp_path / "models" / "b.gguf").write_bytes(b"y" * 10)
    models = LocalModels(tmp_path / "models", ollama_dir=tmp_path / "no-ollama")
    server = server or FakeServer()
    installer = FakeInstaller(installed)
    calls = []

    def default(req):
        body = json.loads(req.content) if req.content else {}
        calls.append((req.url.path, body))
        if body.get("stream"):
            sse = ["data: " + json.dumps({"choices": [{"delta": {"content": "he"}}]}),
                   "data: " + json.dumps({"choices": [{"delta": {"content": "llo"}}]}), "data: [DONE]"]
            return httpx.Response(200, content="\n\n".join(sse).encode())
        return httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}], "usage": {"completion_tokens": 30},
                                          "timings": {"predicted_n": 30, "predicted_ms": 250.0}})
    p = LocalProvider(models, server, installer, client=httpx.AsyncClient(transport=httpx.MockTransport(handler or default)))
    p.calls = calls
    return p, server, installer, models


async def test_health_reflects_runtime_installation(tmp_path):
    p, *_ = make(tmp_path, installed=True)
    assert (await p.health())["ok"] is True and "b11160" in (await p.health())["detail"] and "cuda-12.4" in (await p.health())["detail"]
    p2, *_ = make(tmp_path / "x", installed=False)
    h = await p2.health()
    assert h["ok"] is False and "not installed" in h["detail"].lower()


async def test_list_models_are_the_gguf_files_with_loaded_flag(tmp_path):
    p, server, *_ = make(tmp_path, server=FakeServer(running_model="Qwen3-4B-Q4_K_M.gguf"))
    ms = {m.name: m for m in await p.list_models()}
    assert set(ms) == {"b.gguf", "Qwen3-4B-Q4_K_M.gguf"}
    q = ms["Qwen3-4B-Q4_K_M.gguf"]
    assert q.provider == "local" and q.size_bytes == 2500 and q.quant == "Q4_K_M" and q.loaded is True
    assert ms["b.gguf"].loaded is False


async def test_chat_starts_the_server_for_the_model_then_calls_it(tmp_path):
    p, server, *_ = make(tmp_path)
    assert await p.chat("b.gguf", [{"role": "user", "content": "ping"}], {"num_ctx": 8192, "num_predict": 50}) == "pong"
    assert server.ensured == [("b.gguf", None)]                    # ctx is left to the server, no restart thrash
    path, body = p.calls[0]
    assert path == "/v1/chat/completions" and body["model"] == "b.gguf" and body["max_tokens"] == 50


async def test_chat_raw_maps_llama_server_timings_for_the_test_button(tmp_path):
    p, *_ = make(tmp_path)
    raw = await p.chat_raw("b.gguf", [{"role": "user", "content": "x"}])
    assert raw["message"]["content"] == "pong"
    assert raw["eval_count"] == 30 and raw["eval_duration"] == int(250.0 * 1e6)     # 120 tokens/s


async def test_stream_yields_pieces(tmp_path):
    p, *_ = make(tmp_path)
    assert await collect(p.stream("b.gguf", [{"role": "user", "content": "x"}])) == ["he", "llo"]


async def test_server_failure_becomes_a_provider_error_with_the_reason(tmp_path):
    p, *_ = make(tmp_path, server=FakeServer(fail="llama-server exited while loading the model: out of memory"))
    with pytest.raises(ProviderError, match="out of memory"):
        await p.chat("b.gguf", [])
    with pytest.raises(ProviderError, match="out of memory"):
        await collect(p.stream("b.gguf", []))


async def test_unknown_model_file_is_a_provider_error(tmp_path):
    p, *_ = make(tmp_path)
    p.server.ensure = lambda model, ctx=None: (_ for _ in ()).throw(FileNotFoundError(model))
    with pytest.raises(ProviderError):
        await p.chat("missing.gguf", [])


async def test_embeddings_not_supported_yet(tmp_path):
    p, *_ = make(tmp_path)
    with pytest.raises(ProviderError, match="not supported"):
        await p.embed("b.gguf", "x")


async def test_show_reports_basic_capabilities(tmp_path):
    p, *_ = make(tmp_path)
    assert "completion" in (await p.show("b.gguf"))["capabilities"]


# ------------------------------------------------------------------------ pull dispatch
async def test_pull_runtime_installs_the_named_variant(tmp_path):
    p, _, installer, _ = make(tmp_path)
    ev = await collect(p.pull("runtime:cuda-12.4"))
    assert installer.installs == ["cuda-12.4"] and ev[-1]["status"] == "success"


async def test_pull_ollama_import_and_hf_are_dispatched_to_the_library(tmp_path):
    p, _, _, models = make(tmp_path)
    seen = []
    models.import_ollama = lambda name: (seen.append(("imp", name)), iter([{"status": "success"}]))[1]
    models.download_hf = lambda tag: (seen.append(("hf", tag)), iter([{"status": "success"}]))[1]
    await collect(p.pull("ollama-import:qwen3:4b-instruct"))
    await collect(p.pull("hf.co/u/m-GGUF:Q4_K_M"))
    assert seen == [("imp", "qwen3:4b-instruct"), ("hf", "hf.co/u/m-GGUF:Q4_K_M")]


@pytest.mark.parametrize("bad", ["qwen3:4b", "https://evil.example/x.gguf", "runtime:", ""])
async def test_pull_rejects_unknown_sources(tmp_path, bad):
    p, *_ = make(tmp_path)
    with pytest.raises(ProviderError):
        await collect(p.pull(bad))


# ----------------------------------------------------------------- delete / unload
async def test_delete_stops_the_server_if_it_runs_that_model_then_removes_the_file(tmp_path):
    p, server, _, models = make(tmp_path, server=FakeServer(running_model="b.gguf"))
    await p.delete("b.gguf")
    assert server.stopped == 1 and "b.gguf" not in [m["name"] for m in models.list()]


async def test_delete_leaves_a_server_running_a_different_model_alone(tmp_path):
    p, server, *_ = make(tmp_path, server=FakeServer(running_model="Qwen3-4B-Q4_K_M.gguf"))
    await p.delete("b.gguf")
    assert server.stopped == 0


async def test_delete_missing_or_unsafe_is_a_provider_error(tmp_path):
    p, *_ = make(tmp_path)
    with pytest.raises(ProviderError, match="404"):
        await p.delete("nope.gguf")
    with pytest.raises(ProviderError):
        await p.delete("../x.gguf")


async def test_unload_stops_only_the_matching_model(tmp_path):
    p, server, *_ = make(tmp_path, server=FakeServer(running_model="b.gguf"))
    await p.unload("Qwen3-4B-Q4_K_M.gguf")
    assert server.stopped == 0
    await p.unload("b.gguf")
    assert server.stopped == 1


# ------------------------------------------------------ integrations that already exist
async def test_model_test_button_works_against_the_local_provider(tmp_path):
    def h(req):
        body = json.loads(req.content)
        text = "pong" if "pong" in body["messages"][-1]["content"] else '{"ok": true, "n": 3}' \
            if "JSON" in body["messages"][-1]["content"] else "1, 2, 3"
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}],
                                          "timings": {"predicted_n": 60, "predicted_ms": 500.0}})
    p, *_ = make(tmp_path, handler=h)
    r = await run_model_test(p, "b.gguf")
    assert r["ok"] and r["tokens_per_s"] == 120.0 and r["json_ok"] and r["clean_output"]


async def test_openai_provider_now_passes_timings_through():
    p = OpenAICompatProvider("s", "http://h/v1", client=httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "x"}}], "timings": {"predicted_n": 5}}))))
    assert (await p.chat_raw("m", []))["timings"] == {"predicted_n": 5}


# ------------------------------------------------------------------- ModelConfig wiring
def test_local_is_always_a_provider_and_builds_the_shared_runtime(tmp_path):
    st = Store(tmp_path / "k.db")
    mc = ModelConfig(st, Config(home=tmp_path))
    assert mc.provider_ids() == ["ollama", "local"]
    prov = mc.provider("local")
    assert isinstance(prov, LocalProvider) and mc.provider("local") is prov
    mc.set_role("chat", "local", "b.gguf")
    assert mc.roles()["chat"] == {"provider": "local", "model": "b.gguf"}


def test_runtime_is_a_process_wide_singleton_per_home(tmp_path):
    cfg = Config(home=tmp_path)
    a, b = get_local_runtime(cfg), get_local_runtime(cfg)
    assert a is b and a.server is b.server
    assert a.models.dir == tmp_path / "models"
    assert get_local_runtime(Config(home=tmp_path / "other")) is not a
