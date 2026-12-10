import asyncio
import json

from kai import aio
from kai.audit import Audit
from kai.claude_llm import ClaudeLLM
from kai.config import Config
from kai.gateway_llm import GatewayLLM
from kai.gemini_llm import GeminiLLM
from kai.store import Store
from kai.usage import Budgets, Ledger


class ConcurrentBackend:
    def __init__(self):
        self.last_usage = {}
        self.last_tokens = 0

    async def ask_usage(self, kind: str, prompt: str) -> tuple[str, dict]:
        if "slow" in prompt:
            await asyncio.sleep(0.05)
            u = {"in": 70, "out": 30, "cost": 0.01, "estimated": False, "model": "test-model"}
            self.last_usage = u
            self.last_tokens = 100
            return "slow answer", u
        else:
            await asyncio.sleep(0.005)
            u = {"in": 6, "out": 4, "cost": 0.001, "estimated": False, "model": "test-model"}
            self.last_usage = u
            self.last_tokens = 10
            return "fast answer", u

    async def __call__(self, kind: str, prompt: str) -> str:
        text, u = await self.ask_usage(kind, prompt)
        return text


async def test_concurrent_calls_record_own_usage_not_shared_last_usage(tmp_path):
    st = Store(tmp_path / "test.db")
    lg = Ledger(st)
    au = Audit(st)
    b = Budgets(st, lg)

    backend = ConcurrentBackend()
    gw = GatewayLLM(backend, backend, au, lg, b, sleep=lambda s: None)

    # Launch slow first, then fast; fast completes before slow
    slow_task = asyncio.create_task(gw.ask("plan", "slow prompt", tier="claude", ref="ref:slow", feature="test"))
    fast_task = asyncio.create_task(gw.ask("plan", "fast prompt", tier="claude", ref="ref:fast", feature="test"))

    r_slow, r_fast = await asyncio.gather(slow_task, fast_task)

    assert r_fast.text == "fast answer"
    assert r_fast.in_tokens == 6 and r_fast.out_tokens == 4

    assert r_slow.text == "slow answer"
    assert r_slow.in_tokens == 70 and r_slow.out_tokens == 30

    # Verify ledger records match each call and are not clobbered/inverted
    rows = st.conn.execute("select ref, in_tokens, out_tokens from usage order by id asc").fetchall()
    by_ref = {r["ref"]: (r["in_tokens"], r["out_tokens"]) for r in rows}

    assert by_ref["ref:fast"] == (6, 4)
    assert by_ref["ref:slow"] == (70, 30)


async def test_claude_llm_ask_usage_and_call_backcompat():
    fake_run_output = json.dumps({
        "result": "hello from claude",
        "usage": {"input_tokens": 12, "output_tokens": 8},
        "total_cost_usd": 0.002,
    })

    async def fake_run(cmd, timeout, cwd=None, env=None, input=None, **kw):
        return aio.ProcResult(0, fake_run_output, "")

    llm = ClaudeLLM(Config(), run=fake_run)

    # 1. async ask_usage returns (text, usage)
    text, usage = await llm.ask_usage("review", "test input")
    assert text == "hello from claude"
    assert usage["in"] == 12
    assert usage["out"] == 8
    assert usage["cost"] == 0.002
    assert usage["estimated"] is False
    assert usage["model"] == llm.cfg.claude_model

    # 2. async __call__ returns text, sets last_usage and last_tokens
    text_call = await llm("review", "test input")
    assert text_call == "hello from claude"
    assert llm.last_usage["in"] == 12
    assert llm.last_usage["out"] == 8
    assert llm.last_tokens == 20


def test_claude_llm_sync_caller_works_through_dual():
    fake_run_output = json.dumps({
        "result": "hello from claude",
        "usage": {"input_tokens": 12, "output_tokens": 8},
        "total_cost_usd": 0.002,
    })

    async def fake_run(cmd, timeout, cwd=None, env=None, input=None, **kw):
        return aio.ProcResult(0, fake_run_output, "")

    llm = ClaudeLLM(Config(), run=fake_run)
    sync_res = llm("review", "test input")
    assert sync_res == "hello from claude"
    assert llm.last_tokens == 20

    sync_text, sync_u = llm.ask_usage("review", "test input")
    assert sync_text == "hello from claude"
    assert sync_u["in"] == 12


async def test_gemini_llm_ask_usage_and_call_backcompat():
    fake_run_output = json.dumps({
        "result": "hello from gemini",
        "usage": {"input_tokens": 15, "output_tokens": 10},
        "total_cost_usd": 0.001,
    })

    async def fake_run(cmd, timeout, cwd=None, env=None, input=None, **kw):
        return aio.ProcResult(0, fake_run_output, "")

    llm = GeminiLLM(Config(), run=fake_run)

    # 1. async ask_usage returns (text, usage)
    text, usage = await llm.ask_usage("vision", "test input")
    assert text == "hello from gemini"
    assert usage["in"] == 15
    assert usage["out"] == 10
    assert usage["cost"] == 0.001
    assert usage["estimated"] is False
    assert usage["model"] == "gemini"

    # 2. async __call__ returns text, sets last_usage and last_tokens
    text_call = await llm("vision", "test input")
    assert text_call == "hello from gemini"
    assert llm.last_usage["in"] == 15
    assert llm.last_usage["out"] == 10
    assert llm.last_tokens == 25


def test_gemini_llm_sync_caller_works_through_dual():
    fake_run_output = json.dumps({
        "result": "hello from gemini",
        "usage": {"input_tokens": 15, "output_tokens": 10},
        "total_cost_usd": 0.001,
    })

    async def fake_run(cmd, timeout, cwd=None, env=None, input=None, **kw):
        return aio.ProcResult(0, fake_run_output, "")

    llm = GeminiLLM(Config(), run=fake_run)
    sync_res = llm("vision", "test input")
    assert sync_res == "hello from gemini"
    assert llm.last_tokens == 25

    sync_text, sync_u = llm.ask_usage("vision", "test input")
    assert sync_text == "hello from gemini"
    assert sync_u["in"] == 15
