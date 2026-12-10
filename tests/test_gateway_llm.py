import asyncio

import httpx
import pytest

from kai.audit import Audit
from kai.errors import BadOutput, BudgetStop, ProviderDown, Timeout
from kai.gateway_llm import Breaker, GatewayLLM
from kai.store import Store
from kai.usage import Budgets, Ledger


class Local:
    def __init__(self, outs=None, fail=0):
        self.outs, self.fail, self.calls = outs or ["local-answer"], fail, 0

    async def __call__(self, kind, prompt):
        self.calls += 1
        if self.calls <= self.fail:
            raise RuntimeError("ollama down")
        return self.outs[min(self.calls - 1, len(self.outs) - 1)]

    async def stream(self, kind, prompt):
        yield "he"
        yield "llo"


class Claude:
    last_tokens, last_usage = 0, {}

    def __init__(self, text="claude-answer", fail=False):
        self.text, self.fail, self.calls = text, fail, 0

    async def __call__(self, kind, prompt):
        self.calls += 1
        if self.fail:
            raise RuntimeError("claude cli failed")
        self.last_usage = {"in": 100, "out": 40, "cost": 0.01, "estimated": False}
        self.last_tokens = 140
        return self.text


class Gemini:
    last_tokens, last_usage = 0, {}

    def __init__(self, text="gemini-answer", fail=False):
        self.text, self.fail, self.calls = text, fail, 0

    async def __call__(self, kind, prompt):
        self.calls += 1
        if self.fail:
            raise RuntimeError("gemini cli failed")
        self.last_usage = {"in": 50, "out": 20, "cost": 0.005, "estimated": False}
        self.last_tokens = 70
        return self.text


async def _nosleep(s):
    return None


def mk(tmp_path, local=None, claude=None, **kw):
    st = Store(tmp_path / "d.db")
    lg, au = Ledger(st), Audit(st)
    b = Budgets(st, lg)
    g = GatewayLLM(local or Local(), claude or Claude(), au, lg, b, sleep=_nosleep, **kw)
    return g, st, lg, au, b


async def test_local_call_logged_audited_metered(tmp_path):
    g, st, lg, au, b = mk(tmp_path)
    r = await g.ask("chat", "hi", ref="chat:1", feature="chat")
    assert r.text == "local-answer" and r.tier == "local" and r.estimated
    assert lg.summary()["today"]["local_tokens"] > 0 and lg.summary()["today"]["external_tokens"] == 0
    a = au.query(action="llm.call")[0]
    assert a["outcome"] == "ok" and a["meta"]["tier"] == "local" and "hi" not in str(a)


async def test_heavy_kinds_go_to_claude_with_real_usage(tmp_path):
    g, st, lg, au, b = mk(tmp_path)
    r = await g.ask("plan", "do it")
    assert r.tier == "claude" and r.in_tokens == 100 and r.out_tokens == 40 and not r.estimated
    assert lg.summary()["today"]["external_tokens"] == 140 and g.last_tokens == 140
    assert lg.summary()["today"]["cost_usd"] == pytest.approx(0.01)


async def test_callable_compat_and_last_tokens_reset_for_local(tmp_path):
    g, *_ = mk(tmp_path)
    await g("plan", "x")
    assert g.last_tokens == 140
    assert await g("chat", "x") == "local-answer" and g.last_tokens == 0


async def test_local_retry_then_success(tmp_path):
    loc = Local(fail=1)
    g, *_ = mk(tmp_path, local=loc)
    assert (await g.ask("chat", "x")).text == "local-answer" and loc.calls == 2


async def test_local_down_falls_back_to_claude_for_soft_kinds(tmp_path):
    g, st, lg, au, b = mk(tmp_path, local=Local(fail=99))
    r = await g.ask("summary", "x")
    assert r.tier == "claude" and r.fallback_from == "local"
    assert any(a["action"] == "llm.fallback" for a in au.query())


async def test_no_fallback_when_disabled_raises_typed(tmp_path):
    g, *_ = mk(tmp_path, local=Local(fail=99))
    with pytest.raises(ProviderDown):
        await g.ask("chat", "x", fallback=False)


def test_breaker_opens_and_fails_fast_then_recovers():
    t = [0]
    b = Breaker("ollama", threshold=2, cooldown=30, clock=lambda: t[0])
    assert b.allow()
    b.failure(); b.failure()
    assert b.state() == "open" and not b.allow()
    t[0] = 31
    assert b.allow() and b.state() == "half_open"
    b.success()
    assert b.state() == "closed"


async def test_breaker_skips_provider_without_calling(tmp_path):
    loc = Local(fail=99)
    g, *_ = mk(tmp_path, local=loc)
    for _ in range(3):
        with pytest.raises(ProviderDown):
            await g.ask("chat", "x", fallback=False)
    n = loc.calls
    with pytest.raises(ProviderDown):
        await g.ask("chat", "x", fallback=False)
    assert loc.calls == n  # circuit open: not called


async def test_budget_stop_blocks_claude_but_not_local(tmp_path):
    g, st, lg, au, b = mk(tmp_path)
    b.set(daily=100, monthly=100)
    await g.ask("plan", "x")  # 140 tokens > cap
    with pytest.raises(BudgetStop):
        await g.ask("plan", "x")
    assert (await g.ask("chat", "x")).tier == "local"
    assert au.query(outcome="denied")[0]["error_code"] == "BUDGET_STOP"


async def test_empty_output_is_bad_output(tmp_path):
    g, *_ = mk(tmp_path, local=Local(outs=[""]))
    with pytest.raises(BadOutput):
        await g.ask("chat", "x", fallback=False)


async def test_cache_for_deterministic_prompts(tmp_path):
    loc = Local()
    g, *_ = mk(tmp_path, local=loc)
    await g.ask("route", "same", cache=True)
    await g.ask("route", "same", cache=True)
    assert loc.calls == 1


async def test_stream_metered_and_audited(tmp_path):
    g, st, lg, au, b = mk(tmp_path)
    assert "".join([x async for x in g.stream("chat", "hi")]) == "hello"
    assert lg.summary()["today"]["calls"] == 1 and au.query(action="llm.stream")


async def test_explicit_claude_tier_for_ladder(tmp_path):
    g, *_ = mk(tmp_path)
    assert (await g.ask("chat", "hard question", tier="claude")).tier == "claude"


async def test_health_reports_breakers(tmp_path):
    g, *_ = mk(tmp_path)
    assert g.health()["local"]["state"] == "closed"


async def test_retry_backoff_uses_injected_async_sleep(tmp_path):
    slept = []

    async def fake_sleep(s):
        slept.append(s)
    st = Store(tmp_path / "d.db")
    lg, au = Ledger(st), Audit(st)
    loc = Local(fail=1)
    g = GatewayLLM(loc, Claude(), au, lg, Budgets(st, lg), sleep=fake_sleep, backoff=0.5)
    assert (await g.ask("chat", "x")).text == "local-answer" and slept == [0.5]


async def test_default_sleep_is_real_async_sleep(tmp_path):
    import inspect
    g, *_ = mk(tmp_path)
    assert inspect.iscoroutinefunction(GatewayLLM(Local(), Claude(), None, None, None).sleep)


async def test_httpx_timeout_from_backend_maps_to_timeout(tmp_path):
    class Slow(Local):
        async def __call__(self, kind, prompt):
            self.calls += 1
            raise httpx.ReadTimeout("slow")
    g, *_ = mk(tmp_path, local=Slow())
    with pytest.raises(Timeout) as ei:
        await g.ask("chat", "x", fallback=False)
    assert ei.value.retryable is True


async def test_builtin_timeout_maps_to_timeout(tmp_path):
    class Slow(Local):
        async def __call__(self, kind, prompt):
            raise TimeoutError()
    g, *_ = mk(tmp_path, local=Slow())
    with pytest.raises(Timeout):
        await g.ask("chat", "x", fallback=False)


async def test_cancelled_call_propagates_and_records_nothing(tmp_path):
    started = asyncio.Event()

    class Hang(Local):
        async def __call__(self, kind, prompt):
            started.set()
            await asyncio.sleep(30)
    g, st, lg, au, b = mk(tmp_path, local=Hang())
    t = asyncio.create_task(g.ask("chat", "x", fallback=False))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert lg.summary()["today"]["calls"] == 0 and g.breakers["local"].fails == 0


async def test_stream_closed_early_closes_upstream_and_still_meters(tmp_path):
    closed = []

    class L(Local):
        async def stream(self, kind, prompt):
            try:
                yield "a"
                yield "b"
            finally:
                closed.append(True)
    g, st, lg, au, b = mk(tmp_path, local=L())
    it = g.stream("chat", "hi").__aiter__()
    assert await it.__anext__() == "a"
    await it.aclose()
    assert closed == [True] and lg.summary()["today"]["calls"] == 1


async def test_stream_failure_is_typed_and_opens_breaker_accounting(tmp_path):
    class L(Local):
        async def stream(self, kind, prompt):
            yield "a"
            raise httpx.ReadError("boom")
    g, st, lg, au, b = mk(tmp_path, local=L())
    with pytest.raises(ProviderDown):
        async for _ in g.stream("chat", "hi"):
            pass
    assert g.breakers["local"].fails == 1 and au.query(action="llm.stream")[0]["outcome"] == "fail"


async def test_sync_fake_backends_are_still_accepted(tmp_path):
    class SyncLocal:
        def __call__(self, kind, prompt):
            return "sync-answer"
    g, *_ = mk(tmp_path, local=SyncLocal())
    assert (await g.ask("chat", "x")).text == "sync-answer"


def test_legacy_sync_caller_works_through_dual(tmp_path):
    g, *_ = mk(tmp_path)
    assert g.ask("chat", "x").text == "local-answer"
    assert g("chat", "x") == "local-answer"
    assert "".join(g.stream("chat", "hi")) == "hello"


# ------------------------------------------------------------------ PC-24: gemini (H2) tier

async def test_vision_and_image_kinds_route_to_gemini_by_default(tmp_path):
    g, st, lg, au, b = mk(tmp_path, gemini=Gemini())
    r = await g.ask("vision", "describe this")
    assert r.tier == "gemini" and r.text == "gemini-answer"
    r2 = await g.ask("image", "draw this")
    assert r2.tier == "gemini"


async def test_gemini_tier_records_usage_same_shape_as_claude(tmp_path):
    g, st, lg, au, b = mk(tmp_path, gemini=Gemini())
    r = await g.ask("vision", "x")
    assert r.in_tokens == 50 and r.out_tokens == 20 and not r.estimated
    assert lg.summary()["today"]["external_tokens"] == 70 and g.last_tokens == 70
    assert lg.summary()["today"]["cost_usd"] == pytest.approx(0.005)


async def test_gemini_unconfigured_raises_provider_down_not_crash(tmp_path):
    g, *_ = mk(tmp_path)  # gemini defaults to None
    with pytest.raises(ProviderDown):
        await g.ask("vision", "x")


async def test_claude_failure_falls_back_to_gemini(tmp_path):
    g, st, lg, au, b = mk(tmp_path, claude=Claude(fail=True), gemini=Gemini())
    r = await g.ask("plan", "do it")
    assert r.tier == "gemini" and r.fallback_from == "claude"
    assert any(a["action"] == "llm.fallback" and a["meta"]["to"] == "gemini" for a in au.query())


async def test_budget_check_applies_to_gemini_tier(tmp_path):
    g, st, lg, au, b = mk(tmp_path, gemini=Gemini())
    b.set(daily=50, monthly=100)  # below the 70 tokens/call the fake gemini backend reports
    await g.ask("vision", "x")  # first call: 0/50 used yet, allowed; records 70 tokens
    with pytest.raises(BudgetStop):
        await g.ask("vision", "x")  # second call: 70/50 = 140% -> stop
    assert au.query(outcome="denied")[0]["error_code"] == "BUDGET_STOP"


async def test_health_reports_gemini_breaker(tmp_path):
    g, *_ = mk(tmp_path)
    assert g.health()["gemini"]["state"] == "closed"


async def test_concurrent_calls_record_own_usage(tmp_path):
    class AsyncClaude:
        def __init__(self):
            self.last_usage = {}

        async def ask_usage(self, kind, prompt):
            if "slow" in prompt:
                await asyncio.sleep(0.05)
                u = {"in": 70, "out": 30, "cost": 0.01, "estimated": False, "model": "claude"}
                self.last_usage = u
                return "slow reply", u
            await asyncio.sleep(0.01)
            u = {"in": 10, "out": 5, "cost": 0.001, "estimated": False, "model": "claude"}
            self.last_usage = u
            return "fast reply", u

        async def __call__(self, kind, prompt):
            text, u = await self.ask_usage(kind, prompt)
            return text

    g, st, lg, au, b = mk(tmp_path, claude=AsyncClaude())
    slow_task = asyncio.create_task(g.ask("plan", "slow", tier="claude", ref="call:slow"))
    fast_task = asyncio.create_task(g.ask("plan", "fast", tier="claude", ref="call:fast"))
    r_slow, r_fast = await asyncio.gather(slow_task, fast_task)

    assert r_fast.in_tokens == 10 and r_fast.out_tokens == 5
    assert r_slow.in_tokens == 70 and r_slow.out_tokens == 30

    rows = st.conn.execute("select ref, in_tokens, out_tokens from usage order by id asc").fetchall()
    by_ref = {r["ref"]: (r["in_tokens"], r["out_tokens"]) for r in rows}
    assert by_ref["call:fast"] == (10, 5)
    assert by_ref["call:slow"] == (70, 30)


async def test_ledger_and_audit_record_runs_off_loop_thread(tmp_path):
    import threading

    loop_thread = threading.get_ident()
    thread_ids = []

    class FakeLedger:
        def record(self, *a, **k):
            thread_ids.append(("ledger", threading.get_ident()))

    class FakeAudit:
        def record(self, *a, **k):
            thread_ids.append(("audit", threading.get_ident()))

    st = Store(tmp_path / "d.db")
    b = Budgets(st, Ledger(st))
    g = GatewayLLM(Local(), Claude(), FakeAudit(), FakeLedger(), b, sleep=_nosleep)

    await g.ask("chat", "hi")
    assert len(thread_ids) >= 2
    for kind, tid in thread_ids:
        assert tid != loop_thread, f"{kind} ran on the event loop thread {loop_thread}"

