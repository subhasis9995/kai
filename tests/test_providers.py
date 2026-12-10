import asyncio
import json

import httpx
import pytest

from kai.errors import AppError, Timeout
from kai.providers import ModelInfo, OllamaProvider, OpenAICompatProvider, ProviderError, ProviderTimeout


def client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def ollama(routes):
    """routes: {(method, path): callable(request)->Response | dict}"""
    calls = []

    def h(req):
        calls.append((req.method, req.url.path, json.loads(req.content) if req.content else None))
        r = routes.get((req.method, req.url.path))
        if r is None:
            return httpx.Response(404)
        return r(req) if callable(r) else httpx.Response(200, json=r)
    p = OllamaProvider("http://o:11434", client=client(h))
    p.calls = calls
    return p


async def collect(agen):
    return [x async for x in agen]


TAGS = {"models": [
    {"name": "qwen3:4b-instruct", "size": 2_500_000_000,
     "details": {"family": "qwen3", "parameter_size": "4.0B", "quantization_level": "Q4_K_M"}},
    {"name": "nomic-embed-text:latest", "size": 274_000_000,
     "details": {"family": "nomic-bert", "parameter_size": "137M", "quantization_level": "F16"}}]}
PS = {"models": [{"name": "qwen3:4b-instruct", "size": 3_900_000_000, "size_vram": 3_900_000_000}]}


async def test_health_ok_and_down():
    assert await ollama({("GET", "/api/version"): {"version": "0.34.4"}}).health() == {"ok": True, "detail": "Ollama 0.34.4"}

    def boom(req):
        raise httpx.ConnectError("refused")
    down = await OllamaProvider("http://o", client=client(boom)).health()
    assert down["ok"] is False and "refused" in down["detail"]


async def test_list_models_merges_loaded_state_and_details():
    p = ollama({("GET", "/api/tags"): TAGS, ("GET", "/api/ps"): PS})
    ms = {m.name: m for m in await p.list_models()}
    q = ms["qwen3:4b-instruct"]
    assert isinstance(q, ModelInfo)
    assert (q.params, q.quant, q.family, q.size_bytes) == ("4.0B", "Q4_K_M", "qwen3", 2_500_000_000)
    assert q.loaded is True and q.size_vram == 3_900_000_000 and q.loaded_size == 3_900_000_000
    assert ms["nomic-embed-text:latest"].loaded is False


async def test_list_models_survives_ps_failure():
    p = ollama({("GET", "/api/tags"): TAGS})  # /api/ps -> 404
    assert len(await p.list_models()) == 2


async def test_show_returns_capabilities_and_context():
    p = ollama({("POST", "/api/show"): {"capabilities": ["completion", "tools", "thinking"],
                                         "details": {"family": "qwen3"},
                                         "model_info": {"general.architecture": "qwen3", "qwen3.context_length": 40960}}})
    s = await p.show("qwen3:4b")
    assert s["capabilities"] == ["completion", "tools", "thinking"] and s["context_length"] == 40960
    assert p.calls[0][2] == {"model": "qwen3:4b"}


async def test_chat_sends_options_and_returns_text():
    p = ollama({("POST", "/api/chat"): {"message": {"content": "hi"}, "eval_count": 10, "eval_duration": 1_000_000_000}})
    out = await p.chat("m", [{"role": "user", "content": "x"}], options={"num_ctx": 4096})
    assert out == "hi"
    body = p.calls[0][2]
    assert body["stream"] is False and body["options"]["num_ctx"] == 4096 and body["keep_alive"] == "10m"


async def test_chat_raw_exposes_timing_for_benchmarks():
    p = ollama({("POST", "/api/chat"): {"message": {"content": "hi"}, "eval_count": 50, "eval_duration": 500_000_000}})
    raw = await p.chat_raw("m", [{"role": "user", "content": "x"}])
    assert raw["eval_count"] == 50


async def test_chat_http_error_raises_provider_error():
    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(500, text="boom")})
    with pytest.raises(ProviderError) as ei:
        await p.chat("m", [])
    assert ei.value.retryable is True and ei.value.code == "PROVIDER_DOWN"


async def test_chat_4xx_is_not_retryable():
    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(400, text="bad")})
    with pytest.raises(ProviderError) as ei:
        await p.chat("m", [])
    assert ei.value.retryable is False


async def test_chat_timeout_maps_to_timeout_error():
    def slow(req):
        raise httpx.ReadTimeout("slow", request=req)
    with pytest.raises(Timeout) as ei:
        await OllamaProvider("http://o", client=client(slow)).chat("m", [])
    assert isinstance(ei.value, ProviderTimeout) and isinstance(ei.value, ProviderError)
    assert ei.value.code == "TIMEOUT" and ei.value.retryable is True


async def test_connect_error_maps_to_provider_down_retryable():
    def refuse(req):
        raise httpx.ConnectError("refused")
    with pytest.raises(ProviderError) as ei:
        await OllamaProvider("http://o", client=client(refuse)).chat("m", [])
    assert ei.value.code == "PROVIDER_DOWN" and ei.value.retryable is True and isinstance(ei.value.cause, httpx.ConnectError)


async def test_bad_json_payload_is_not_retryable():
    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(200, content=b"<html>not json")})
    with pytest.raises(ProviderError) as ei:
        await p.chat("m", [])
    assert ei.value.retryable is False


async def test_stream_yields_pieces_and_skips_blank():
    body = "\n".join([json.dumps({"message": {"content": "a"}}), "", json.dumps({"message": {"content": "b"}}),
                      json.dumps({"message": {"content": ""}, "done": True})]).encode()
    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(200, content=body)})
    assert await collect(p.stream("m", [])) == ["a", "b"]
    assert p.calls[0][2]["stream"] is True


async def test_stream_bad_chunk_raises_provider_error():
    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(200, content=b"not json\n")})
    with pytest.raises(ProviderError):
        await collect(p.stream("m", []))


async def test_stream_can_be_closed_early_and_closes_the_http_stream():
    closed = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            try:
                for i in range(1000):
                    yield (json.dumps({"message": {"content": str(i)}}) + "\n").encode()
                    await asyncio.sleep(0)
            finally:
                closed.append(True)

        async def aclose(self):
            closed.append("aclose")

    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(200, stream=Body())})
    gen = p.stream("m", [])
    it = gen.__aiter__()
    assert await it.__anext__() == "0"
    await it.aclose()
    assert closed, "upstream response stream must be closed"


async def test_stream_cancellation_propagates():
    started = asyncio.Event()

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            started.set()
            await asyncio.sleep(30)
            yield b""

    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(200, stream=Body())})

    async def run():
        return await collect(p.stream("m", []))
    t = asyncio.create_task(run())
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_embed():
    p = ollama({("POST", "/api/embed"): {"embeddings": [[0.1, 0.2]]}})
    assert await p.embed("e", "hello") == [0.1, 0.2]


async def test_embed_missing_field_is_bad_output_not_keyerror():
    p = ollama({("POST", "/api/embed"): {}})
    with pytest.raises(ProviderError):
        await p.embed("e", "hello")


async def test_pull_streams_progress_and_completes():
    lines = [{"status": "pulling manifest"},
             {"status": "pulling abc", "digest": "sha256:abc", "total": 100, "completed": 40},
             {"status": "pulling abc", "digest": "sha256:abc", "total": 100, "completed": 100},
             {"status": "success"}]
    p = ollama({("POST", "/api/pull"): lambda r: httpx.Response(200, content="\n".join(map(json.dumps, lines)).encode())})
    ev = await collect(p.pull("qwen3:0.6b"))
    assert ev[1]["completed"] == 40 and ev[-1]["status"] == "success"
    assert p.calls[0][2] == {"model": "qwen3:0.6b", "stream": True}


async def test_pull_error_line_raises():
    p = ollama({("POST", "/api/pull"): lambda r: httpx.Response(200, content=json.dumps({"error": "pull model manifest: 412"}).encode())})
    with pytest.raises(ProviderError, match="412"):
        await collect(p.pull("gemma4:12b"))


async def test_pull_http_error_raises():
    p = ollama({("POST", "/api/pull"): lambda r: httpx.Response(500)})
    with pytest.raises(ProviderError):
        await collect(p.pull("x"))


async def test_delete_and_unload_requests():
    p = ollama({("DELETE", "/api/delete"): {}, ("POST", "/api/generate"): {}})
    await p.delete("old:model")
    await p.unload("big:model")
    assert p.calls[0][:2] == ("DELETE", "/api/delete") and p.calls[0][2] == {"model": "old:model"}
    assert p.calls[1][2] == {"model": "big:model", "keep_alive": 0}


async def test_delete_missing_raises():
    p = ollama({("DELETE", "/api/delete"): lambda r: httpx.Response(404, text="not found")})
    with pytest.raises(ProviderError):
        await p.delete("nope")


def test_legacy_sync_caller_still_works_through_dual():
    """A not-yet-migrated thread calls the provider synchronously (aio.dual bridge)."""
    p = ollama({("POST", "/api/chat"): {"message": {"content": "hi"}}})
    assert p.chat("m", []) == "hi"


def test_legacy_sync_stream_iteration_works():
    body = (json.dumps({"message": {"content": "a"}}) + "\n").encode()
    p = ollama({("POST", "/api/chat"): lambda r: httpx.Response(200, content=body)})
    assert list(p.stream("m", [])) == ["a"]


async def test_error_types_are_app_errors():
    assert issubclass(ProviderError, AppError) and ProviderError("x").retryable is True


# ---------------------------------------------------------------- OpenAI-compatible
def oai(handler, key=None):
    p = OpenAICompatProvider("myserver", "http://127.0.0.1:8080/v1", api_key=key, client=client(handler))
    return p


async def test_oai_list_models_and_health():
    seen = {}

    def h(req):
        seen["auth"] = req.headers.get("authorization")
        seen["url"] = str(req.url)
        return httpx.Response(200, json={"data": [{"id": "llama-3.2-3b"}, {"id": "qwen"}]})
    p = oai(h, key="sekret")
    assert [m.name for m in await p.list_models()] == ["llama-3.2-3b", "qwen"]
    assert (await p.health())["ok"] is True
    assert seen["auth"] == "Bearer sekret" and "sekret" not in seen["url"]


async def test_oai_no_auth_header_without_key():
    seen = {}

    def h(req):
        seen.update(req.headers)
        return httpx.Response(200, json={"data": []})
    await oai(h).list_models()
    assert "authorization" not in seen


async def test_oai_chat_and_stream():
    def h(req):
        body = json.loads(req.content)
        if body.get("stream"):
            sse = ["data: " + json.dumps({"choices": [{"delta": {"content": "he"}}]}),
                   "data: " + json.dumps({"choices": [{"delta": {"content": "llo"}}]}), "data: [DONE]"]
            return httpx.Response(200, content="\n\n".join(sse).encode())
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})
    p = oai(h)
    assert await p.chat("m", [{"role": "user", "content": "x"}]) == "hello"
    assert await collect(p.stream("m", [{"role": "user", "content": "x"}])) == ["he", "llo"]


async def test_oai_bad_payload_is_typed_not_keyerror():
    p = oai(lambda r: httpx.Response(200, json={"oops": 1}))
    with pytest.raises(ProviderError) as ei:
        await p.chat("m", [])
    assert ei.value.retryable is False


async def test_oai_timeout_maps_to_timeout():
    def slow(req):
        raise httpx.ConnectTimeout("slow", request=req)
    with pytest.raises(Timeout):
        await oai(slow).chat("m", [])


async def test_oai_embed():
    p = oai(lambda r: httpx.Response(200, json={"data": [{"embedding": [1.0, 2.0]}]}))
    assert await p.embed("m", "t") == [1.0, 2.0]


async def test_oai_pull_delete_unsupported():
    p = oai(lambda r: httpx.Response(200, json={}))
    with pytest.raises(ProviderError, match="not supported"):
        await collect(p.pull("m"))
    with pytest.raises(ProviderError, match="not supported"):
        await p.delete("m")


async def test_oai_health_down():
    def boom(req):
        raise httpx.ConnectError("no route")
    assert (await oai(boom).health())["ok"] is False
