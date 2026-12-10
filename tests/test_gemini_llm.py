import asyncio
import json
import subprocess

import pytest

from kai import aio
from kai.config import Config
from kai.errors import ProviderDown, Timeout
from kai.gemini_llm import GeminiLLM


class Fake:
    def __init__(self, out, rc=0):
        self.out, self.rc, self.calls = out, rc, []

    async def __call__(self, cmd, timeout, env=None, cwd=None, input=None, **kw):
        self.calls.append(cmd)
        self.input = input
        self.cwd = cwd
        return aio.ProcResult(self.rc, self.out, "")


async def test_uses_output_format_json():
    f = Fake(json.dumps({"result": "hi", "usage": {"input_tokens": 3, "output_tokens": 4}}))
    llm = GeminiLLM(Config(), run=f)
    assert await llm("vision", "x") == "hi"
    cmd = f.calls[0]
    assert cmd[cmd.index("-p") + 1]
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert llm.last_tokens == 7
    assert llm.last_usage["cost"] == 0.0
    assert llm.last_usage["estimated"] is False


async def test_failure_raises():
    with pytest.raises(ProviderDown, match="boom"):
        await GeminiLLM(Config(), run=Fake("boom", rc=1))("image", "x")


async def test_plain_text_output_estimates_tokens():
    llm = GeminiLLM(Config(), run=Fake("y" * 80))
    assert await llm("vision", "p" * 40) == "y" * 80
    assert llm.last_tokens > 0
    assert llm.last_usage["estimated"] is True


async def test_runs_in_given_cwd_not_project_dir(tmp_path):
    f = Fake("ok")
    await GeminiLLM(Config(), run=f, cwd=tmp_path)("vision", "x")
    assert f.cwd == tmp_path


async def test_timeout_maps_to_retryable_timeout():
    async def slow(cmd, timeout, *a, **k):
        raise Timeout("gemini timed out")
    with pytest.raises(Timeout) as ei:
        await GeminiLLM(Config(), run=slow)("vision", "x")
    assert ei.value.retryable is True


async def test_legacy_subprocess_timeout_is_mapped():
    async def slow(cmd, timeout, *a, **k):
        raise subprocess.TimeoutExpired(cmd, timeout)
    with pytest.raises(Timeout):
        await GeminiLLM(Config(), run=slow, timeout=1)("vision", "x")


async def test_cli_not_installed_is_provider_down_not_retryable():
    async def missing(cmd, timeout, *a, **k):
        from kai.errors import AppError
        raise AppError("cannot start 'gemini'")
    with pytest.raises(ProviderDown) as ei:
        await GeminiLLM(Config(), run=missing)("vision", "x")
    assert ei.value.retryable is False


async def test_cancellation_propagates_and_is_not_wrapped():
    started = asyncio.Event()

    async def hang(cmd, timeout, *a, **k):
        started.set()
        await asyncio.sleep(30)

    t = asyncio.create_task(GeminiLLM(Config(), run=hang)("vision", "x"))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


def test_legacy_sync_caller_works_through_dual():
    f = Fake("ok")
    assert GeminiLLM(Config(), run=f)("vision", "x") == "ok"
