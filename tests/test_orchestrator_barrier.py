"""Fork-join completion barrier in the main Store (RT-07, PRT-10, PRF-42)."""
import asyncio

import pytest

from kai.orchestrator_barrier import CANCELLED, COMPLETED, PARTIAL, PENDING, BarrierManager
from kai.store import Store

pytestmark = pytest.mark.fast


def _bm(tmp_path, bus=None):
    return BarrierManager(Store(tmp_path / "kai.db"), event_bus=bus)


async def test_barrier_holds_until_all_complete(tmp_path):
    bm = _bm(tmp_path)
    bid = await bm.create("parent_run_1", ["sub_1", "sub_2", "sub_3"])
    assert not await bm.is_ready(bid)
    b = await bm.get(bid)
    assert b["pending_tasks"] == 3 and b["status"] == PENDING

    await bm.task_completed(bid, "sub_1", success=True, result={"summary": "1"})
    await bm.task_completed(bid, "sub_2", success=True, result={"summary": "2"})
    assert (await bm.get(bid))["pending_tasks"] == 1
    res = await bm.task_completed(bid, "sub_3", success=True, result={"summary": "3"})
    assert await bm.is_ready(bid)
    assert res["status"] == COMPLETED and res["pending_tasks"] == 0 and len(res["results"]) == 3


async def test_barrier_partial_failure(tmp_path):
    bm = _bm(tmp_path)
    bid = await bm.create("parent_run_2", ["t1", "t2"])
    await bm.task_completed(bid, "t1", success=True, result="ok")
    res = await bm.task_completed(bid, "t2", success=False, result="error in t2")
    assert res["status"] == PARTIAL and res["results"]["t2"]["success"] is False


async def test_repeat_report_is_idempotent(tmp_path):
    events = []

    class Bus:
        def publish(self, t, d):
            events.append(d)
    bm = _bm(tmp_path, Bus())
    bid = await bm.create("p", ["a", "b"])
    await bm.task_completed(bid, "a", success=True)
    again = await bm.task_completed(bid, "a", success=False)
    assert again["duplicate"] is True and again["pending_tasks"] == 1
    b = await bm.get(bid)
    assert b["pending_tasks"] == 1 and b["results"]["a"]["success"] is True and b["status"] == PENDING
    assert len(events) == 1   # the repeat published nothing


async def test_unknown_ids_are_rejected(tmp_path):
    bm = _bm(tmp_path)
    bid = await bm.create("p", ["a"])
    with pytest.raises(ValueError):
        await bm.task_completed(bid, "zzz", success=True)
    with pytest.raises(ValueError):
        await bm.task_completed("bar_missing", "a", success=True)
    with pytest.raises(ValueError):
        await bm.create("p", ["a", "a"])


async def test_empty_barrier_completes_at_once(tmp_path):
    bm = _bm(tmp_path)
    bid = await bm.create("p", [])
    assert await bm.is_ready(bid)
    assert (await bm.get(bid))["status"] == COMPLETED


async def test_cancel_marks_pending_barrier_and_ignores_later_reports(tmp_path):
    bm = _bm(tmp_path)
    bid = await bm.create("p", ["a", "b"])
    await bm.task_completed(bid, "a", success=True)
    c = await bm.cancel(bid)
    assert c["status"] == CANCELLED and await bm.is_ready(bid)
    late = await bm.task_completed(bid, "b", success=True)
    assert late["duplicate"] is True and (await bm.get(bid))["status"] == CANCELLED
    assert [b["barrier_id"] for b in await bm.for_run("p")] == [bid]


async def test_concurrent_barrier_completion(tmp_path):
    bm = _bm(tmp_path)
    subtasks = [f"task_{i}" for i in range(10)]
    bid = await bm.create("parent_run_concurrent", subtasks)

    async def complete(t):
        await asyncio.sleep(0.01)
        await bm.task_completed(bid, t, success=True, result=f"done {t}")
    await asyncio.gather(*(complete(t) for t in subtasks))
    b = await bm.get(bid)
    assert b["pending_tasks"] == 0 and b["status"] == COMPLETED and len(b["results"]) == 10


async def test_barrier_publishes_progress_after_the_transaction(tmp_path):
    events = []
    st = Store(tmp_path / "kai.db")

    class Bus:
        def publish(self, ev_type, data):
            # the store lock is free: a subscriber may read the barrier straight away
            assert st.conn._lock.acquire(blocking=False)
            st.conn._lock.release()
            events.append((ev_type, data))
    bm = BarrierManager(st, event_bus=Bus())
    bid = await bm.create("parent_stream_1", ["sub_1", "sub_2"])
    await bm.task_completed(bid, "sub_1", success=True, result="ok 1")
    assert events[0][0] == "barrier_progress"
    assert events[0][1]["last_completed_subtask"] == "sub_1" and events[0][1]["pending_tasks"] == 1
    await bm.task_completed(bid, "sub_2", success=True, result="ok 2")
    assert events[1][1]["pending_tasks"] == 0 and events[1][1]["status"] == COMPLETED
