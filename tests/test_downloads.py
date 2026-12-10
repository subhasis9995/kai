import asyncio

import pytest

from kai.downloads import JobManager
from kai.providers import ProviderError


class FakePull:
    """Provider whose pull() yields scripted events; optionally blocks on a gate before the Nth event."""

    def __init__(self, events, gate_at=None, boom_at=None):
        self.events, self.gate_at, self.boom_at = events, gate_at, boom_at
        self.gate, self.started, self.closed = asyncio.Event(), asyncio.Event(), False
        self.pulled = []

    async def pull(self, model):
        self.pulled.append(model)
        try:
            for i, ev in enumerate(self.events):
                if i == self.gate_at:
                    self.started.set()
                    await asyncio.wait_for(self.gate.wait(), 5)
                if i == self.boom_at:
                    raise ProviderError("pull model manifest: file does not exist")
                yield ev
        finally:
            self.closed = True


def L(digest, total, completed):
    return {"status": f"pulling {digest[:6]}", "digest": digest, "total": total, "completed": completed}


def mgr(provider):
    return JobManager(lambda pid: provider)


async def wait(job_mgr, jid, timeout=5):
    assert await job_mgr.wait(jid, timeout), "job did not finish"
    return job_mgr.get(jid)


async def test_successful_pull_reports_progress_and_done():
    p = FakePull([{"status": "pulling manifest"}, L("aaaaaa1", 100, 50), L("aaaaaa1", 100, 100), {"status": "success"}])
    m = mgr(p)
    j = await wait(m, (await m.start("qwen3:0.6b"))["id"])
    assert j["status"] == "done" and j["pct"] == 100 and j["model"] == "qwen3:0.6b"
    assert j["finished_at"] and p.pulled == ["qwen3:0.6b"]


async def test_progress_sums_all_layers():
    p = FakePull([L("aaaaaa1", 100, 100), L("bbbbbb2", 300, 0), L("bbbbbb2", 300, 150), {"status": "success"}], gate_at=3)
    m = mgr(p)
    jid = (await m.start("x"))["id"]
    await asyncio.wait_for(p.started.wait(), 5)
    j = m.get(jid)
    assert j["status"] == "running" and j["completed"] == 250 and j["total"] == 400 and j["pct"] == 62
    p.gate.set()
    await wait(m, jid)


async def test_cancel_stops_and_closes_stream():
    p = FakePull([L("aaaaaa1", 100, 10), L("aaaaaa1", 100, 20), L("aaaaaa1", 100, 30), L("aaaaaa1", 100, 40)], gate_at=1)
    m = mgr(p)
    jid = (await m.start("big:model"))["id"]
    await asyncio.wait_for(p.started.wait(), 5)
    assert m.cancel(jid) is True
    p.gate.set()
    j = await wait(m, jid)
    assert j["status"] == "cancelled" and p.closed is True


async def test_error_is_reported_on_the_job():
    p = FakePull([{"status": "pulling manifest"}, {"status": "x"}], boom_at=1)
    m = mgr(p)
    j = await wait(m, (await m.start("nope:1b"))["id"])
    assert j["status"] == "error" and "does not exist" in j["error"]


async def test_duplicate_start_returns_same_running_job():
    p = FakePull([L("aaaaaa1", 100, 10), L("aaaaaa1", 100, 20)], gate_at=1)
    m = mgr(p)
    a = await m.start("same:model")
    await asyncio.wait_for(p.started.wait(), 5)
    b = await m.start("same:model")
    assert a["id"] == b["id"] and p.pulled == ["same:model"]
    p.gate.set()
    await wait(m, a["id"])


async def test_restart_after_finish_creates_new_job():
    m = mgr(FakePull([{"status": "success"}]))
    a = await wait(m, (await m.start("m"))["id"])
    b = await m.start("m")
    assert a["id"] != b["id"]
    await wait(m, b["id"])


async def test_list_newest_first_and_history_capped():
    m = JobManager(lambda pid: FakePull([{"status": "success"}]), keep=3)
    ids = []
    for i in range(5):
        ids.append((await m.start(f"m{i}"))["id"])
        await m.wait(ids[-1], 5)
    listed = [j["model"] for j in m.list()]
    assert listed == ["m4", "m3", "m2"]


async def test_unknown_job_and_cancel_of_finished_job():
    m = mgr(FakePull([{"status": "success"}]))
    assert m.get("nope") is None and m.cancel("nope") is False
    jid = (await m.start("m"))["id"]
    await wait(m, jid)
    assert m.cancel(jid) is False


async def test_provider_without_download_support_fails_cleanly():
    from kai.providers import OpenAICompatProvider
    m = JobManager(lambda pid: OpenAICompatProvider("srv", "http://h/v1"))
    j = await wait(m, (await m.start("x", provider="srv"))["id"])
    assert j["status"] == "error" and "not supported" in j["error"]


async def test_bad_model_name_rejected_before_starting():
    m = mgr(FakePull([]))
    for bad in ["", "  ", "a b", "x;rm -rf", "../../etc"]:
        with pytest.raises(ValueError):
            await m.start(bad)


async def test_valid_model_names_accepted():
    m = mgr(FakePull([{"status": "success"}]))
    for ok in ["qwen3:4b-instruct", "hf.co/unsloth/Qwen3.5-4B-GGUF:Q4_K_M", "nomic-embed-text", "user/model:tag"]:
        await wait(m, (await m.start(ok))["id"])


async def test_legacy_sync_generator_provider_still_works():
    class Legacy:
        def pull(self, model):
            yield L("aaaaaa1", 10, 5)
            yield {"status": "success"}
    m = JobManager(lambda pid: Legacy())
    j = await wait(m, (await m.start("m"))["id"])
    assert j["status"] == "done"


async def test_cancel_interrupts_a_stalled_stream_and_closes_it():
    p = FakePull([L("aaaaaa1", 100, 10), L("aaaaaa1", 100, 20)], gate_at=1)
    m = mgr(p)
    jid = (await m.start("big:model"))["id"]
    await asyncio.wait_for(p.started.wait(), 5)
    assert m.cancel(jid) is True          # gate never set: only task cancellation can end this
    j = await wait(m, jid)
    assert j["status"] == "cancelled" and p.closed is True


async def test_aclose_cancels_running_jobs():
    p = FakePull([L("aaaaaa1", 100, 10), L("aaaaaa1", 100, 20)], gate_at=1)
    m = mgr(p)
    jid = (await m.start("big:model"))["id"]
    await asyncio.wait_for(p.started.wait(), 5)
    await m.aclose()
    assert m.get(jid)["status"] == "cancelled" and p.closed


def test_sync_caller_still_works_through_the_bridge():
    class Legacy:
        def pull(self, model):
            yield {"status": "success"}
    m = JobManager(lambda pid: Legacy())
    jid = m.start("m")["id"]
    assert m.wait(jid, 5) and m.get(jid)["status"] == "done"
