import asyncio
import json
import subprocess

import pytest

from kai import aio
from kai.claude_llm import ClaudeLLM, CompositeLLM
from kai.config import Config
from kai.errors import ProviderDown, Timeout


class Fake:
    def __init__(self, out, rc=0):
        self.out, self.rc, self.calls = out, rc, []

    async def __call__(self, cmd, timeout, env=None, cwd=None, input=None):
        self.calls.append(cmd)
        self.input = input
        self.cwd = cwd
        return aio.ProcResult(self.rc, self.out, "")


async def test_uses_sonnet5_low_and_json_output():
    f = Fake(json.dumps({"result": "hi", "usage": {"input_tokens": 3, "output_tokens": 4}}))
    llm = ClaudeLLM(Config(), run=f)
    assert await llm("review", "x") == "hi"
    cmd = f.calls[0]
    assert cmd[cmd.index("--model") + 1] == "claude-sonnet-5"
    assert cmd[cmd.index("--effort") + 1] == "low"
    assert llm.last_tokens == 7


async def test_failure_raises():
    with pytest.raises(ProviderDown, match="boom"):
        await ClaudeLLM(Config(), run=Fake("boom", rc=1))("plan", "x")


async def test_plain_text_output_estimates_tokens():
    llm = ClaudeLLM(Config(), run=Fake("y" * 80))
    assert await llm("plan", "p" * 40) == "y" * 80
    assert llm.last_tokens > 30  # includes system prompt


async def test_composite_routes_by_kind():
    async def heavy(k, p): return "H"
    async def soft(k, p): return "S"
    c = CompositeLLM(heavy=heavy, soft=soft)
    assert [await c(k, "x") for k in ("plan", "review", "reflect", "ingest", "summary")] == ["H", "H", "H", "H", "S"]


async def test_composite_soft_falls_back_to_heavy():
    async def bad(k, p): raise RuntimeError("down")
    async def heavy(k, p): return "H"
    assert await CompositeLLM(heavy=heavy, soft=bad)("summary", "x") == "H"


async def test_runs_in_given_cwd_not_project_dir(tmp_path):
    f = Fake("ok")
    await ClaudeLLM(Config(), run=f, cwd=tmp_path)("plan", "x")
    assert f.cwd == tmp_path


async def test_timeout_maps_to_retryable_timeout():
    async def slow(cmd, timeout, *a, **k):
        raise Timeout("claude timed out")
    with pytest.raises(Timeout) as ei:
        await ClaudeLLM(Config(), run=slow)("plan", "x")
    assert ei.value.retryable is True


async def test_legacy_subprocess_timeout_is_mapped():
    async def slow(cmd, timeout, *a, **k):
        raise subprocess.TimeoutExpired(cmd, timeout)
    with pytest.raises(Timeout):
        await ClaudeLLM(Config(), run=slow, timeout=1)("plan", "x")


async def test_cli_not_installed_is_provider_down_not_retryable():
    async def missing(cmd, timeout, *a, **k):
        from kai.errors import AppError
        raise AppError("cannot start 'claude'")
    with pytest.raises(ProviderDown) as ei:
        await ClaudeLLM(Config(), run=missing)("plan", "x")
    assert ei.value.retryable is False


async def test_default_runner_really_times_out_and_kills_child(tmp_path):
    """The default runner is aio.run_process: a hung CLI is killed at the deadline (no orphan)."""
    import sys

    from kai.claude_llm import _run
    with pytest.raises(Timeout):
        await _run([sys.executable, "-c", "import time; time.sleep(30)"], 0.5)


async def test_cancellation_propagates_and_is_not_wrapped():
    started = asyncio.Event()

    async def hang(cmd, timeout, *a, **k):
        started.set()
        await asyncio.sleep(30)

    t = asyncio.create_task(ClaudeLLM(Config(), run=hang)("plan", "x"))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


def test_legacy_sync_caller_works_through_dual():
    f = Fake("ok")
    assert ClaudeLLM(Config(), run=f)("plan", "x") == "ok"


AUTH_ERROR = json.dumps({"type": "result", "is_error": True, "terminal_reason": "api_error", "total_cost_usd": 0,
                         "result": "Failed to authenticate: OAuth session expired and could not be refreshed", "usage": {}})


async def test_a_cli_error_is_reported_by_its_message_not_as_raw_json():
    with pytest.raises(ProviderDown) as ei:
        await ClaudeLLM(Config(), run=Fake(AUTH_ERROR, rc=1))("plan", "x")
    assert ei.value.message.startswith("Claude Code: Failed to authenticate: OAuth session expired")
    assert "{" not in ei.value.message


async def test_a_sign_in_problem_tells_the_user_how_to_fix_it():
    with pytest.raises(ProviderDown) as ei:
        await ClaudeLLM(Config(), run=Fake(AUTH_ERROR, rc=1))("plan", "x")
    assert "claude" in ei.value.hint.lower() and "sign in" in ei.value.hint.lower()


async def test_an_error_result_with_exit_code_zero_is_still_an_error_not_an_answer():
    """The CLI can exit 0 with is_error=true; the error text must never be handed back as the model's reply."""
    with pytest.raises(ProviderDown) as ei:
        await ClaudeLLM(Config(), run=Fake(AUTH_ERROR, rc=0))("plan", "x")
    assert "Failed to authenticate" in ei.value.message


async def test_other_cli_errors_keep_their_own_text():
    err = json.dumps({"is_error": True, "result": "Model not found: nope", "usage": {}})
    with pytest.raises(ProviderDown) as ei:
        await ClaudeLLM(Config(), run=Fake(err, rc=1))("plan", "x")
    assert "Model not found: nope" in ei.value.message and "sign in" not in ei.value.hint.lower()


async def test_a_normal_answer_that_mentions_authentication_is_not_an_error():
    ok = json.dumps({"is_error": False, "result": "Failed to authenticate is a common error", "usage": {"input_tokens": 1, "output_tokens": 1}})
    assert await ClaudeLLM(Config(), run=Fake(ok))("plan", "x") == "Failed to authenticate is a common error"
