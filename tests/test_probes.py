import asyncio
import subprocess

import httpx
import pytest

from kai.config import Config
from kai.probes import probe_claude, probe_gemini, probe_google, probe_ollama, run_all

CFG = Config(google_api_key="k")

def fake_run(outputs):
    """outputs: list of (returncode, stdout) consumed in order."""
    calls = []
    async def run(cmd, timeout, env=None):
        calls.append((cmd, env))
        rc, out = outputs.pop(0)
        return subprocess.CompletedProcess(cmd, rc, out, "")
    run.calls = calls
    return run

async def test_claude_ok():
    r = await probe_claude(CFG, run=fake_run([(0, "2.1.0 (Claude Code)"), (0, "OK")]), which=lambda b: "/x")
    assert r.status == "ok"

async def test_claude_missing():
    assert (await probe_claude(CFG, run=fake_run([]), which=lambda b: None)).status == "fail"

async def test_claude_bad_reply():
    r = await probe_claude(CFG, run=fake_run([(0, "v"), (1, "auth error")]), which=lambda b: "/x")
    assert r.status == "fail" and "auth" in r.detail

async def test_claude_timeout():
    async def run(cmd, timeout, env=None): raise subprocess.TimeoutExpired(cmd, timeout)
    assert (await probe_claude(CFG, run=run, which=lambda b: "/x")).status == "fail"

async def test_gemini_ok():
    assert (await probe_gemini(CFG, run=fake_run([(0, "0.5"), (0, "OK")]), which=lambda b: "/x")).status == "ok"

async def test_gemini_missing():
    assert (await probe_gemini(CFG, run=fake_run([]), which=lambda b: None)).status == "fail"

def _ollama_client(models, chat_ok=True):
    def handler(req):
        p = req.url.path
        if p == "/api/tags": return httpx.Response(200, json={"models": [{"name": m} for m in models]})
        if p == "/api/chat": return httpx.Response(200, json={"message": {"content": "OK"}}) if chat_ok else httpx.Response(500)
        if p == "/api/embed": return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))

async def test_ollama_ok():
    c = Config(local_model="m", embed_model="e")
    assert (await probe_ollama(c, client=_ollama_client(["m:latest", "e:latest"]))).status == "ok"

async def test_ollama_model_missing():
    r = await probe_ollama(Config(local_model="m", embed_model="e"), client=_ollama_client(["e"]))
    assert r.status == "fail" and "ollama pull m" in r.detail

async def test_ollama_down():
    def h(req): raise httpx.ConnectError("no")
    r = await probe_ollama(CFG, client=httpx.AsyncClient(transport=httpx.MockTransport(h)))
    assert r.status == "fail"

async def test_google_skip_without_key():
    assert (await probe_google(Config(google_api_key=""), client=None)).status == "skip"

async def test_google_ok_and_key_not_leaked():
    def h(req):
        assert "k-secret" not in str(req.url)  # key must go in header
        assert req.headers["x-goog-api-key"] == "k-secret"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
    c = httpx.AsyncClient(transport=httpx.MockTransport(h))
    assert (await probe_google(Config(google_api_key="k-secret"), client=c)).status == "ok"

async def test_google_bad_key():
    c = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": {"message": "API key not valid"}})))
    r = await probe_google(Config(google_api_key="bad"), client=c)
    assert r.status == "fail" and "bad" not in r.detail

async def test_run_all_mock_never_touches_world():
    rs = await run_all(CFG, mock=True)
    assert len(rs) == 4 and all(r.status == "ok" for r in rs)

async def test_gemini_gets_api_key_env():
    run = fake_run([(0, "0.5"), (0, "OK")])
    await probe_gemini(Config(google_api_key="kk"), run=run, which=lambda b: "/x")
    assert run.calls[1][1]["GEMINI_API_KEY"] == "kk"


async def test_default_cli_runner_times_out_typed_and_kills(tmp_path):
    import sys

    from kai.errors import Timeout
    from kai.probes import _run
    with pytest.raises(Timeout):
        await _run([sys.executable, "-c", "import time; time.sleep(30)"], 0.5)


async def test_cli_probe_reports_run_process_timeout_as_fail():
    from kai.errors import Timeout

    async def run(cmd, timeout, env=None):
        raise Timeout("slow")
    r = await probe_claude(CFG, run=run, which=lambda b: "/x", timeout=3)
    assert r.status == "fail" and "timeout" in r.detail


async def test_http_timeout_is_a_failed_probe_not_an_exception():
    def h(req):
        raise httpx.ReadTimeout("slow", request=req)
    r = await probe_ollama(CFG, client=httpx.AsyncClient(transport=httpx.MockTransport(h)))
    assert r.status == "fail"


async def test_cancelled_probe_propagates():
    started = asyncio.Event()

    async def run(cmd, timeout, env=None):
        started.set()
        await asyncio.sleep(30)
    t = asyncio.create_task(probe_claude(CFG, run=run, which=lambda b: "/x"))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


def test_legacy_sync_caller_works():
    assert len(run_all(CFG, mock=True)) == 4
