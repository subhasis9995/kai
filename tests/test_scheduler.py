import asyncio
import datetime

import pytest

from kai.audit import Audit
from kai.errors import ProviderDown
from kai.profile import ProfileStore
from kai.scheduler import Scheduler
from kai.store import Store

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def utc(y, m, d, hh, mm):
    """An IST wall-clock time expressed in UTC."""
    return datetime.datetime(y, m, d, hh, mm, tzinfo=IST).astimezone(datetime.UTC)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def mk(tmp_path, t):
    st = Store(tmp_path / "d.db")
    clock = Clock(t)
    s = Scheduler(st, Audit(st), ProfileStore(st), clock=clock, retry_minutes=15, max_attempts=3)
    return s, clock, st


async def test_runs_once_per_day_after_due_time(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 7, 0))
    ran = []
    s.register("brief", lambda day: ran.append(day), "07:30")
    assert await s.tick() == [] and ran == []  # not due yet
    clock.t = utc(2026, 9, 25, 7, 31)
    assert await s.tick() == ["brief"] and ran == [datetime.date(2026, 9, 25)]
    clock.t = utc(2026, 9, 25, 12, 0)
    assert await s.tick() == [] and len(ran) == 1  # idempotent per day
    clock.t = utc(2026, 9, 26, 7, 30)
    assert await s.tick() == ["brief"] and ran[-1] == datetime.date(2026, 9, 26)


async def test_catch_up_when_pc_was_off_at_scheduled_time(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 10, 42))  # login at 10:42, brief was due 07:30
    ran = []
    s.register("brief", lambda day: ran.append(1), "07:30")
    assert await s.tick() == ["brief"] and ran == [1]


async def test_state_survives_restart(tmp_path):
    s, clock, st = mk(tmp_path, utc(2026, 9, 25, 8, 0))
    ran = []
    s.register("brief", lambda day: ran.append(1), "07:30")
    await s.tick()
    s2 = Scheduler(st, Audit(st), ProfileStore(st), clock=clock)
    s2.register("brief", lambda day: ran.append(2), "07:30")
    assert await s2.tick() == [] and ran == [1]


async def test_failure_retries_with_backoff_then_gives_up_and_reports(tmp_path):
    s, clock, st = mk(tmp_path, utc(2026, 9, 25, 8, 0))
    fails, calls = [], []

    def boom(day):
        calls.append(clock.t)
        raise ProviderDown("web down")

    s.register("brief", boom, "07:30", on_giveup=lambda name, err: fails.append((name, err.code)))
    assert await s.tick() == [] and len(calls) == 1  # failed attempt 1, not counted as ran
    clock.t += datetime.timedelta(minutes=5)
    await s.tick()
    assert len(calls) == 1  # backoff: not yet
    clock.t += datetime.timedelta(minutes=11)
    await s.tick()
    assert len(calls) == 2
    clock.t += datetime.timedelta(minutes=31)
    await s.tick()
    assert len(calls) == 3 and fails == [("brief", "PROVIDER_DOWN")]
    clock.t += datetime.timedelta(hours=1)
    await s.tick()
    assert len(calls) == 3  # gave up for today
    row = s.status()[0]
    assert row["last_status"] == "fail" and row["last_error"] == "PROVIDER_DOWN"
    clock.t = utc(2026, 9, 26, 7, 45)
    await s.tick()
    assert len(calls) == 4  # next day tries again


async def test_unexpected_exception_is_contained_and_audited(tmp_path):
    s, clock, st = mk(tmp_path, utc(2026, 9, 25, 8, 0))
    s.register("bad", lambda day: 1 / 0, "07:30")
    s.register("good", lambda day: None, "07:30")
    assert await s.tick() == ["good"]  # one job crashing never blocks another
    a = Audit(st).query(action="job.run", outcome="fail")
    assert a and a[0]["target"] == "bad" and a[0]["error_code"] == "INTERNAL"


async def test_run_now_force_and_disable(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 6, 0))
    ran = []
    s.register("brief", lambda day: ran.append(day), "07:30")
    assert (await s.run_now("brief")).ok and len(ran) == 1  # manual run ignores the clock
    s.set_enabled("brief", False)
    clock.t = utc(2026, 9, 26, 9, 0)
    assert await s.tick() == []
    with pytest.raises(Exception):
        await s.run_now("nope")


async def test_at_time_can_follow_profile(tmp_path):
    s, clock, st = mk(tmp_path, utc(2026, 9, 25, 6, 50))
    ps = ProfileStore(st)
    ps.update({"brief_time": "06:45"})
    ran = []
    s.register("brief", lambda day: ran.append(1), lambda: ps.get().brief_time)
    assert await s.tick() == ["brief"]


async def test_status_lists_next_run(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 6, 0))
    s.register("brief", lambda day: None, "07:30")
    row = s.status()[0]
    assert row["name"] == "brief" and row["at"] == "07:30" and row["last_run_day"] is None and row["enabled"] is True


async def test_scheduled_tick_skips_job_that_is_running_manually(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 9, 0))
    gate, started, calls = asyncio.Event(), asyncio.Event(), []

    async def slow(day):
        calls.append(day)
        started.set()
        await gate.wait()

    s.register("brief", slow, "07:30")
    assert await s.run_async("brief") is True
    await asyncio.wait_for(started.wait(), 1)
    assert await s.tick() == [] and len(calls) == 1  # catch-up must not start a second copy
    assert await s.run_async("brief") is False
    assert (await s.run_now("brief")).error.code == "CONFLICT"
    gate.set()
    for _ in range(100):
        if not s.running:
            break
        await asyncio.sleep(0.02)
    assert not s.running and s.sup.running == []


async def test_background_tick_runs_jobs_in_parallel_so_slow_job_never_blocks_brief(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 9, 0))
    gate, brief_done = asyncio.Event(), asyncio.Event()

    async def brief(day):
        brief_done.set()

    async def slow(day):
        await gate.wait()

    s.register("brief", brief, "07:30")
    s.register("slow_ai", slow, "07:40")
    assert await s.tick(background=True) == []
    await asyncio.wait_for(brief_done.wait(), 1)  # brief finished while slow_ai still running
    assert "slow_ai" in s.running
    gate.set()
    await s.stop()
    assert not s.running


async def test_sync_handlers_run_off_the_loop(tmp_path):
    import threading
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 9, 0))
    seen = []
    s.register("brief", lambda day: seen.append(threading.current_thread().name), "07:30")
    assert await s.tick() == ["brief"]
    assert seen and seen[0] != threading.current_thread().name  # never blocked the loop thread


async def test_stop_cancels_running_job_and_releases_claim(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 9, 0))
    started, cleaned = asyncio.Event(), []

    async def hang(day):
        started.set()
        try:
            await asyncio.sleep(3600)
        finally:
            cleaned.append(1)

    s.register("hang", hang, "07:30")
    assert await s.run_async("hang") is True
    await asyncio.wait_for(started.wait(), 1)
    await s.stop()
    assert cleaned == [1] and not s.running and s.sup.running == []


async def test_loop_runs_ticks_with_injected_sleep_and_reaps_jobs_on_cancel(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 9, 0))
    started, sleeps = asyncio.Event(), []

    async def hang(day):
        started.set()
        await asyncio.sleep(3600)

    async def fake_sleep(sec):
        sleeps.append(sec)
        await started.wait()
        await asyncio.sleep(3600)

    s.register("hang", hang, "07:30")
    task = asyncio.create_task(s.loop(interval=30, sleep=fake_sleep))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert sleeps == [30] and not s.running and s.sup.running == []  # job cancelled with the loop, nothing leaked


async def test_loop_ends_when_stop_event_set(tmp_path):
    s, clock, _ = mk(tmp_path, utc(2026, 9, 25, 6, 0))
    stop = asyncio.Event()
    task = asyncio.create_task(s.loop(stop=stop, interval=3600))
    await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 2)
