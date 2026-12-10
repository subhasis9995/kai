import asyncio
import threading

import pytest

from kai.errors import PolicyDenied
from kai.killswitch import KillSwitch
from kai.store import Store


def test_sync_semantics_are_unchanged_and_persisted(tmp_path):
    st = Store(tmp_path / "d.db")
    ks = KillSwitch(st)
    assert not ks.paused
    ks.check()
    ks.pause("because")
    assert ks.paused and ks.reason == "because"
    with pytest.raises(PolicyDenied):
        ks.check()
    assert KillSwitch(st).paused                      # a restart does not silently resume
    ks.resume()
    assert not ks.paused and not KillSwitch(st).paused


async def test_wait_resumed_returns_immediately_when_running_and_times_out_when_paused():
    ks = KillSwitch()
    assert await ks.wait_resumed() is True
    ks.pause()
    assert await ks.wait_resumed(within=0.05) is False
    assert ks._waiters == []                           # a timed-out waiter is not left registered


async def test_wait_resumed_wakes_on_resume_from_this_loop():
    ks = KillSwitch()
    ks.pause()
    t = asyncio.create_task(ks.wait_resumed(within=5))
    await asyncio.sleep(0.05)
    assert not t.done()
    ks.resume()
    assert await asyncio.wait_for(t, 1) is True


async def test_wait_resumed_wakes_on_resume_from_a_foreign_thread_without_polling():
    ks = KillSwitch()
    ks.pause()
    t = asyncio.create_task(ks.wait_resumed())
    await asyncio.sleep(0.05)
    threading.Thread(target=ks.resume).start()
    assert await asyncio.wait_for(t, 2) is True


async def test_wait_paused_wakes_on_pause_and_many_waiters_all_wake():
    ks = KillSwitch()
    ts = [asyncio.create_task(ks.wait_paused()) for _ in range(5)]
    await asyncio.sleep(0.05)
    ks.pause("x")
    assert await asyncio.wait_for(asyncio.gather(*ts), 1) == [True] * 5
    assert ks._waiters == []


async def test_cancelled_waiter_is_unregistered():
    ks = KillSwitch()
    ks.pause()
    t = asyncio.create_task(ks.wait_resumed())
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert ks._waiters == []
