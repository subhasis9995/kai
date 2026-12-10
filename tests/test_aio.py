import asyncio
import os
import sys
import threading

import pytest

from kai import aio
from kai.errors import AppError, ProviderDown, Timeout


async def test_run_blocking_runs_off_loop_and_keeps_context():
    from kai.log import get_cid, set_cid
    set_cid("cid-1")
    main = threading.get_ident()
    tid, cid = await aio.run_blocking(lambda: (threading.get_ident(), get_cid()))
    assert tid != main and cid == "cid-1"


async def test_run_process_ok_and_input():
    r = await aio.run_process([sys.executable, "-c", "import sys;print(sys.stdin.read().upper())"], input="abc")
    assert r.ok and r.stdout.strip() == "ABC"


async def test_run_process_timeout_kills_child():
    with pytest.raises(Timeout):
        await aio.run_process([sys.executable, "-c", "import time;time.sleep(30)"], timeout=0.5)


async def test_run_process_cancel_kills_child():
    t = asyncio.create_task(aio.run_process([sys.executable, "-c", "import time;time.sleep(30)"], timeout=None))
    await asyncio.sleep(0.4)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_run_process_missing_exe_and_check():
    with pytest.raises(AppError):
        await aio.run_process(["definitely-not-a-binary-xyz"])
    with pytest.raises(AppError):
        await aio.run_process([sys.executable, "-c", "raise SystemExit(3)"], check=True)


async def test_stream_process_lines_delivers_each_line_in_order():
    seen = []
    r = await aio.stream_process_lines(
        [sys.executable, "-c", "print('a'); print('b'); print('c')"], idle_timeout=5, on_line=seen.append)
    assert r.ok and [line.strip() for line in seen] == ["a", "b", "c"]  # CRLF on Windows child stdout


async def test_stream_process_lines_idle_timeout_kills_child():
    with pytest.raises(Timeout):
        await aio.stream_process_lines(
            [sys.executable, "-c", "print('first', flush=True); import time; time.sleep(30)"],
            idle_timeout=0.5, on_line=lambda line: None)


async def test_supervisor_logs_failure_and_cancels(caplog):
    sup = aio.TaskSupervisor()

    async def boom():
        raise ValueError("x")

    async def forever():
        await asyncio.sleep(60)

    sup.spawn(boom(), "boom")
    sup.spawn(forever(), "forever")
    await asyncio.sleep(0.05)
    assert sup.running == ["forever"]
    assert any("boom" in r.getMessage() for r in caplog.records)
    await sup.cancel_all()
    assert sup.running == []


async def test_retry_only_on_retryable_and_never_swallows_cancel():
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ProviderDown("down")
        return "ok"

    sleeps = []

    async def fake_sleep(d):
        sleeps.append(d)

    assert await aio.retry(flaky, attempts=3, sleep=fake_sleep) == "ok" and len(sleeps) == 2

    async def bad():
        raise AppError("nope")

    with pytest.raises(AppError):
        await aio.retry(bad, attempts=3, sleep=fake_sleep)

    async def cancelled():
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await aio.retry(cancelled, attempts=3, retry_on=lambda e: True, sleep=fake_sleep)


async def test_gather_bounded_limit_and_order():
    live = peak = 0

    async def work(i):
        nonlocal live, peak
        live += 1
        peak = max(peak, live)
        await asyncio.sleep(0.01)
        live -= 1
        return i

    assert await aio.gather_bounded([work(i) for i in range(10)], limit=3) == list(range(10))
    assert peak <= 3


async def test_gather_bounded_return_exceptions():
    async def ok():
        return 1

    async def bad():
        raise ValueError("v")

    out = await aio.gather_bounded([ok(), bad()], return_exceptions=True)
    assert out[0] == 1 and isinstance(out[1], ValueError)


async def test_periodic_survives_failure_and_stops():
    n, stop = [0], asyncio.Event()

    def tick():
        n[0] += 1
        if n[0] == 1:
            raise RuntimeError("once")
        if n[0] >= 3:
            stop.set()

    await asyncio.wait_for(aio.periodic(tick, 0.01, stop=stop), 2)
    assert n[0] >= 3


def test_run_sync_without_loop():
    async def f():
        return 7

    assert aio.run_sync(f()) == 7


async def test_run_sync_inside_loop_is_rejected():
    async def f():
        return 1

    c = f()
    with pytest.raises(RuntimeError):
        aio.run_sync(c)
    c.close()


async def test_dual_returns_coroutine_in_loop():
    @aio.dual
    async def f(x):
        return x * 2

    assert await f(4) == 8


def test_dual_blocks_in_plain_thread_and_stream_both_ways():
    @aio.dual
    async def f(x):
        await asyncio.sleep(0)
        return x * 2

    @aio.dual_stream
    async def g(n):
        for i in range(n):
            yield i

    assert f(3) == 6 and list(g(3)) == [0, 1, 2]


async def test_dual_stream_async_iteration():
    @aio.dual_stream
    async def g(n):
        for i in range(n):
            yield i

    assert [i async for i in g(3)] == [0, 1, 2]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # a zombie is dead for our purposes
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group path")
async def test_kill_tree_cancel_kills_grandchildren(tmp_path):
    """PX-07 / X-D7: cancelling a streamed job must take the whole child tree down, not only the process we started."""
    pidfile = tmp_path / "grandchild.pid"
    script = tmp_path / "tree.py"
    script.write_text(
        "import subprocess, sys, time\n"
        f"g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(g.pid))\n"
        "print('ready', flush=True)\ntime.sleep(60)\n")
    ready = asyncio.Event()
    task = asyncio.create_task(aio.stream_process_lines([sys.executable, str(script)], idle_timeout=30, kill_tree=True,
                                                         on_line=lambda _l: ready.set()))
    await asyncio.wait_for(ready.wait(), 10)
    grandchild = int(pidfile.read_text())
    assert _alive(grandchild)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    for _ in range(50):
        if not _alive(grandchild):
            break
        await asyncio.sleep(0.1)
    assert not _alive(grandchild)


async def test_kill_tree_on_windows_uses_taskkill_tree_flag(monkeypatch):
    """The Windows branch shells out to `taskkill /T /F /PID <pid>`; asserted without needing Windows."""
    calls: list[list[str]] = []

    async def fake_exec(*args, **kw):
        calls.append(list(args))

        class P:
            async def wait(self):
                return 0
        return P()

    class Proc:
        pid, returncode = 4242, None

        def kill(self):
            calls.append(["proc.kill"])

        async def wait(self):
            self.returncode = 1
            return 1

    monkeypatch.setattr(aio, "_IS_WINDOWS", True)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    await aio._reap(Proc(), tree=True)
    assert ["taskkill", "/PID", "4242", "/T", "/F"] in calls
