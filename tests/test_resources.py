import asyncio
import threading
import time
import types

import pytest

from kai.audit import Audit
from kai.resources import Janitor, ModelResources
from kai.store import Store


class FakeOllama:
    id = "ollama"

    def __init__(self, loaded):
        self.loaded, self.unloaded = list(loaded), []

    async def ps(self):
        return [{"name": m} for m in self.loaded]

    async def unload(self, model):
        self.unloaded.append(model)
        self.loaded = [m for m in self.loaded if m != model]


class FakeServer:
    def __init__(self, model=None):
        self.model, self.stopped = model, 0

    async def status(self):
        return {"running": bool(self.model), "model": self.model}


class FakeLocal:
    id = "local"

    def __init__(self, model=None):
        self.server = FakeServer(model)
        self.unloaded = []

    async def unload(self, model):
        self.unloaded.append(model)
        self.server.model = None


class FakeMC:
    def __init__(self, ollama, local, roles):
        self._p, self._roles = {"ollama": ollama, "local": local}, roles

    def provider(self, pid):
        return self._p[pid]

    def roles(self):
        return self._roles


ROLES = {"chat": {"provider": "ollama", "model": "qwen3:4b-instruct"}, "router": {"provider": "ollama", "model": "qwen3:4b-instruct"},
         "embeddings": {"provider": "ollama", "model": "nomic-embed-text"}}


def mk(tmp_path, ollama_loaded=(), local_model=None, roles=None, idle=10, single=True):
    o, l = FakeOllama(ollama_loaded), FakeLocal(local_model)
    clock = types.SimpleNamespace(t=0.0)
    res = ModelResources(FakeMC(o, l, roles or ROLES), Audit(Store(tmp_path / "d.db")), clock=lambda: clock.t,
                         idle_minutes=idle, single_resident=single)
    return res, o, l, clock


async def test_switching_models_unloads_the_old_one_first(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["gemma4:12b"])
    await res.before_use("ollama", "qwen3:4b-instruct")
    assert o.unloaded == ["gemma4:12b"]


async def test_embedding_model_is_protected_and_current_model_untouched(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["qwen3:4b-instruct", "nomic-embed-text:latest", "old-model"])
    await res.before_use("ollama", "qwen3:4b-instruct")
    assert o.unloaded == ["old-model"]


async def test_switching_engine_frees_the_other_engine(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["qwen3:4b-instruct"], local_model="gemma4-12b.gguf")
    await res.before_use("local", "gemma4-12b.gguf")
    assert o.unloaded == ["qwen3:4b-instruct"] and l.unloaded == []
    await res.before_use("ollama", "qwen3:4b-instruct")
    assert l.unloaded == ["gemma4-12b.gguf"]


async def test_check_is_cached_briefly_so_calls_stay_cheap(tmp_path):
    res, o, l, clock = mk(tmp_path)
    calls = []
    orig = res._resident

    async def counting():
        calls.append(1)
        return await orig()
    res._resident = counting
    for _ in range(20):
        await res.before_use("ollama", "qwen3:4b-instruct")
    assert len(calls) == 1
    clock.t += 10
    await res.before_use("ollama", "qwen3:4b-instruct")
    assert len(calls) == 2


async def test_single_resident_can_be_disabled(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["other"], single=False)
    await res.before_use("ollama", "qwen3:4b-instruct")
    assert o.unloaded == []


async def test_free_unneeded_after_role_change(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["qwen3:4b-instruct", "gemma3:270m", "nomic-embed-text"])
    await res.free_unneeded()
    assert o.unloaded == ["gemma3:270m"]


async def test_idle_models_are_freed_after_timeout(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["qwen3:4b-instruct"], idle=10)
    await res.before_use("ollama", "qwen3:4b-instruct")
    clock.t += 5 * 60
    await res.free_idle()
    assert o.unloaded == []
    clock.t += 6 * 60
    await res.free_idle()
    assert o.unloaded == ["qwen3:4b-instruct"]


async def test_unknown_resident_model_gets_a_grace_period_not_instant_unload(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["qwen3:4b-instruct"], idle=10)
    await res.free_idle()
    assert o.unloaded == []  # first sighting starts the timer
    clock.t += 11 * 60
    await res.free_idle()
    assert o.unloaded == ["qwen3:4b-instruct"]


async def test_unload_all_and_failures_are_contained_and_audited(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["a", "b"], local_model="x.gguf")
    await res.unload_all()
    assert sorted(o.unloaded) == ["a", "b"] and l.unloaded == ["x.gguf"]

    async def boom(model):
        raise RuntimeError("ollama down")

    o.loaded = ["c"]
    o.unload = boom
    await res.unload_all()  # must not raise
    a = res.audit.query(action="model.unload", outcome="fail")
    assert a and a[0]["target"] == "ollama" and "model" not in a[0]["meta"]


async def test_provider_errors_while_listing_do_not_raise(tmp_path):
    res, o, l, clock = mk(tmp_path)
    async def down():
        raise RuntimeError("down")
    o.ps = down
    assert await res.resident() == []
    await res.before_use("ollama", "x")


async def test_janitor_runs_all_steps_and_survives_a_failing_one(tmp_path):
    steps = []
    j = Janitor()
    j.add("a", lambda: steps.append("a"))
    j.add("boom", lambda: 1 / 0)
    j.add("c", lambda: steps.append("c"))
    assert await j.tick() == {"a": True, "boom": False, "c": True} and steps == ["a", "c"]


async def test_janitor_daily_step_runs_once_per_day(tmp_path):
    n = []
    clock = types.SimpleNamespace(day=1)
    j = Janitor(today=lambda: clock.day)
    j.add("purge", lambda: n.append(1), daily=True)
    await j.tick(); await j.tick()
    assert len(n) == 1
    clock.day = 2
    await j.tick()
    assert len(n) == 2


def test_janitor_loop_stops_promptly_and_releases_thread():
    ev = threading.Event()
    j = Janitor()
    ticks = []
    j.add("t", lambda: ticks.append(1))
    th = threading.Thread(target=j.loop, kwargs={"stop": ev.is_set, "sleeper": ev.wait, "interval": 30})
    th.start()
    time.sleep(0.1)
    ev.set()
    th.join(2)
    assert not th.is_alive() and ticks


async def test_janitor_steps_may_be_async_and_sync_steps_run_off_the_loop():
    seen = []

    async def astep():
        seen.append("async")

    def sstep():
        seen.append(threading.current_thread() is threading.main_thread())
    j = Janitor()
    j.add("a", astep)
    j.add("s", sstep)
    assert await j.tick() == {"a": True, "s": True} and seen == ["async", False]


async def test_janitor_start_stop_runs_a_supervised_periodic_task():
    ticks = []
    j = Janitor()
    j.add("t", lambda: ticks.append(1))
    await j.start(interval=0.01)
    await j.start(interval=0.01)                     # idempotent: still one task
    for _ in range(200):
        await asyncio.sleep(0.01)
        if len(ticks) >= 3:
            break
    assert len(ticks) >= 3 and j._sup.running == ["janitor"]
    await j.stop()
    n = len(ticks)
    await asyncio.sleep(0.05)
    assert j._sup.running == [] and len(ticks) == n


async def test_janitor_stop_without_start_is_harmless():
    await Janitor().stop()


async def test_cancelling_before_use_releases_the_lock(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["old"])
    gate = asyncio.Event()
    orig = o.unload

    async def slow(model):
        gate.set()
        await asyncio.sleep(30)
        await orig(model)
    o.unload = slow
    t = asyncio.create_task(res.before_use("ollama", "qwen3:4b-instruct"))
    await asyncio.wait_for(gate.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    o.unload = orig
    await asyncio.wait_for(res.free_unneeded(), 2)      # lock is free again (would hang if leaked)


async def test_concurrent_before_use_calls_unload_once(tmp_path):
    res, o, l, clock = mk(tmp_path, ollama_loaded=["old"])
    await asyncio.gather(*[res.before_use("ollama", "qwen3:4b-instruct") for _ in range(5)])
    assert o.unloaded == ["old"]


def test_legacy_sync_callers_still_work():
    class MC:
        def provider(self, pid):
            raise RuntimeError("no engines")

        def roles(self):
            return ROLES
    res = ModelResources(MC())
    assert res.status()["resident"] == []
    res.before_use("ollama", "x")
