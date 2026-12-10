"""Async runtime helpers: the ONLY place threads, blocking calls and process spawning are sanctioned.

- run_blocking     offload a blocking call (sync lib, disk IO) to one bounded executor, context preserved
- run_process      async subprocess with timeout; kills the child on timeout or cancellation
- stream_process_lines  async subprocess, line-streamed with a per-line idle timeout (PC-25/C-H2)
- TaskSupervisor   owns background tasks: holds references, logs failures, cancels on shutdown
- retry            async exponential backoff + jitter (only on retryable errors, never swallows cancellation)
- gather_bounded   structured, semaphore-bounded fan-out (TaskGroup)
- periodic         cancellable interval loop (replaces `while not stop(): ...; time.sleep(n)`)
- run_sync         TEMPORARY bridge for sync callers during the migration; removed when the last sync caller is gone
"""
from __future__ import annotations

import asyncio
import contextvars
import functools
import inspect
import logging
import os
import random
import subprocess
import threading
from collections.abc import Awaitable, Callable, Iterable
from concurrent.futures import Future as ConcurrentFuture
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, TypeVar

from .errors import AppError, Timeout

log = logging.getLogger("kai.aio")
T = TypeVar("T")

_EXECUTOR = ThreadPoolExecutor(max_workers=min(32, (os.cpu_count() or 2) * 4), thread_name_prefix="kai-blocking")


async def run_blocking(fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Run a blocking callable off the event loop. Context variables (correlation id) are carried over."""
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    return await loop.run_in_executor(_EXECUTOR, functools.partial(ctx.run, fn, *args, **kwargs))


# ------------------------------------------------------------------ subprocess
@dataclass
class ProcResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


_IS_WINDOWS = os.name == "nt"


async def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill `proc` and every descendant. POSIX: the child leads its own session (see `stream_process_lines`), so the
    whole process group goes. Windows: `taskkill /T /F` walks the tree (a descendant that detached itself is out of reach)."""
    if _IS_WINDOWS:
        try:
            killer = await asyncio.create_subprocess_exec("taskkill", "/PID", str(proc.pid), "/T", "/F",
                                                          stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(killer.wait(), 10)
        except (OSError, TimeoutError):  # pragma: no cover - fall back to the single child below
            log.warning("taskkill failed for pid=%s", proc.pid)
        return
    try:
        os.killpg(proc.pid, 9)  # SIGKILL; pgid == pid because of start_new_session
    except (ProcessLookupError, PermissionError):
        pass


async def _reap(proc: asyncio.subprocess.Process, tree: bool = False) -> None:
    if tree:
        await _kill_tree(proc)
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), 5)
    except TimeoutError:  # pragma: no cover - kill did not land
        log.warning("child pid=%s did not exit after kill", proc.pid)


async def run_process(args: list[str], *, timeout: float | None = 60, input: str | bytes | None = None,
                      env: dict | None = None, cwd: str | os.PathLike | None = None, check: bool = False,
                      encoding: str = "utf-8", errors: str = "replace") -> ProcResult:
    """Run a command without blocking the loop. On timeout or cancellation the child is killed and reaped.
    Raises Timeout (retryable) on deadline, AppError on `check` failure or when the executable is missing."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=cwd)
    except (FileNotFoundError, PermissionError, OSError) as e:
        raise AppError(f"cannot start {args[0]!r}: {e}", cause=e) from e
    data = input.encode(encoding) if isinstance(input, str) else input
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout)
    except TimeoutError as e:
        await _reap(proc)
        raise Timeout(f"{args[0]} timed out after {timeout}s", cause=e) from e
    except BaseException:  # includes CancelledError: never leave an orphan
        await _reap(proc)
        raise
    res = ProcResult(proc.returncode if proc.returncode is not None else -1,
                     out.decode(encoding, errors), err.decode(encoding, errors))
    if check and not res.ok:
        raise AppError(f"{args[0]} exited {res.returncode}: {res.stderr[:200]}")
    return res


def process_to_completed(res: ProcResult) -> subprocess.CompletedProcess:
    """Adapter for code that still expects subprocess.CompletedProcess fields."""
    return subprocess.CompletedProcess([], res.returncode, res.stdout, res.stderr)


async def stream_process_lines(args: list[str], *, input: str | bytes | None = None, idle_timeout: float = 300, on_line: Callable[[str], Any] | None = None,
                               env: dict | None = None, cwd: str | os.PathLike | None = None,
                               encoding: str = "utf-8", errors: str = "replace", kill_tree: bool = False) -> ProcResult:
    """Run a command without blocking the loop, calling `on_line(line)` (sync or async) as each stdout line arrives.
    Generic streaming mechanism (PC-25/C-H2): line framing and idle-timeout semantics live here because they apply to
    any long-running, chatty child process; interpreting what a line MEANS (e.g. Claude's stream-json events) is the
    caller's job, not this one's.

    Unlike `run_process`'s single wall-clock deadline, the deadline here resets on every line: only *silence* longer
    than `idle_timeout` seconds is a timeout, so a long-but-chatty run never trips it. On an idle-timeout breach or
    cancellation the child is killed and reaped (never left orphaned), mirroring `run_process`. `kill_tree=True` makes
    that kill reach the child's descendants too (new session on POSIX, `taskkill /T` on Windows)."""
    group = {"start_new_session": True} if kill_tree and not _IS_WINDOWS else {}
    stdin_mode = asyncio.subprocess.PIPE if input is not None else asyncio.subprocess.DEVNULL
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=stdin_mode,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env, cwd=cwd, **group)
    except (FileNotFoundError, PermissionError, OSError) as e:
        raise AppError(f"cannot start {args[0]!r}: {e}", cause=e) from e

    if input is not None and proc.stdin is not None:
        try:
            data = input.encode(encoding) if isinstance(input, str) else input
            proc.stdin.write(data)
            await proc.stdin.drain()
            proc.stdin.close()
        except (BrokenPipeError, ConnectionResetError):
            pass

    stderr_chunks: list[bytes] = []

    async def _drain_stderr() -> None:
        assert proc.stderr is not None
        while True:
            chunk = await proc.stderr.read(4096)
            if not chunk:
                return
            stderr_chunks.append(chunk)

    stderr_task = asyncio.get_running_loop().create_task(_drain_stderr())
    lines: list[str] = []
    try:
        assert proc.stdout is not None
        while True:
            try:
                raw = await asyncio.wait_for(proc.stdout.readline(), idle_timeout)
            except TimeoutError as e:
                stderr_task.cancel()
                await _reap(proc, kill_tree)
                raise Timeout(f"{args[0]} idle for {idle_timeout}s with no output", cause=e) from e
            if not raw:  # EOF: child closed stdout
                break
            line = raw.decode(encoding, errors)
            lines.append(line)
            if on_line is not None:
                r = on_line(line)
                if inspect.isawaitable(r):
                    await r
        await proc.wait()
    except BaseException:  # includes CancelledError: never leave an orphan
        stderr_task.cancel()
        await _reap(proc, kill_tree)
        raise
    try:
        await asyncio.wait_for(stderr_task, 5)
    except TimeoutError:  # pragma: no cover - stderr pump did not land in time
        stderr_task.cancel()
    stderr = b"".join(stderr_chunks).decode(encoding, errors)
    return ProcResult(proc.returncode if proc.returncode is not None else -1, "".join(lines), stderr)


# ------------------------------------------------------------------ tasks
class TaskSupervisor:
    """Owns background tasks. No fire-and-forget: every task is referenced, named and its failure is logged."""

    def __init__(self, name: str = "tasks"):
        self.name, self._tasks = name, set()

    def spawn(self, coro: Awaitable[T], name: str | None = None) -> asyncio.Task[T]:
        task = asyncio.get_running_loop().create_task(coro, name=name)  # type: ignore[arg-type]
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.error("background task %s failed: %s", task.get_name(), exc, exc_info=exc)

    @property
    def running(self) -> list[str]:
        return sorted(t.get_name() for t in self._tasks if not t.done())

    async def cancel_all(self, timeout: float = 5.0) -> None:
        tasks = [t for t in self._tasks if not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=timeout)
            for t in pending:
                log.warning("task %s ignored cancellation for %ss", t.get_name(), timeout)


async def periodic(fn: Callable[[], Awaitable[Any] | Any], interval: float, *, stop: asyncio.Event | None = None,
                   name: str = "periodic", run_first: bool = True) -> None:
    """Call `fn` every `interval` seconds until `stop` is set or the task is cancelled. One failure never ends the loop."""
    stop = stop or asyncio.Event()
    first = run_first
    while not stop.is_set():
        if not first:
            try:
                await asyncio.wait_for(stop.wait(), interval)
                return
            except TimeoutError:
                pass
        first = False
        try:
            r = fn()
            if asyncio.iscoroutine(r) or isinstance(r, asyncio.Future):
                await r
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - loop survives a failing tick
            log.exception("%s tick failed", name)


# ------------------------------------------------------------------ retry / fan-out
def _retryable(e: BaseException) -> bool:
    return bool(getattr(e, "retryable", False))


async def retry(fn: Callable[[], Awaitable[T]], *, attempts: int = 3, base: float = 0.5, cap: float = 8.0,
                jitter: float = 0.25, retry_on: Callable[[BaseException], bool] = _retryable,
                sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> T:
    """Exponential backoff with jitter. Retries only when `retry_on(exc)`; CancelledError always propagates."""
    last: BaseException | None = None
    for i in range(attempts):
        try:
            return await fn()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - classified by retry_on
            last = e
            if i == attempts - 1 or not retry_on(e):
                raise
            delay = min(cap, base * 2 ** i) * (1 + random.uniform(-jitter, jitter))
            log.warning("retry %s/%s after %.2fs: %s", i + 1, attempts - 1, delay, e)
            await sleep(delay)
    raise last  # pragma: no cover - loop always returns or raises


async def gather_bounded(coros: Iterable[Awaitable[T]], limit: int = 8, *, return_exceptions: bool = False) -> list[Any]:
    """Run awaitables concurrently (at most `limit` at once), results in input order. Structured: a failure cancels
    siblings unless `return_exceptions`."""
    sem = asyncio.Semaphore(max(1, limit))
    items = list(coros)
    out: list[Any] = [None] * len(items)

    async def one(i: int, c: Awaitable[T]) -> None:
        async with sem:
            if return_exceptions:
                try:
                    out[i] = await c
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001
                    out[i] = e
            else:
                out[i] = await c

    async with asyncio.TaskGroup() as tg:
        for i, c in enumerate(items):
            tg.create_task(one(i, c))
    return out


# ------------------------------------------------------------------ temporary sync bridge (removed at AS-12)
_APP_LOOP: asyncio.AbstractEventLoop | None = None
_legacy_lock = threading.Lock()
_legacy: tuple[asyncio.AbstractEventLoop, threading.Thread] | None = None


def set_app_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    global _APP_LOOP
    _APP_LOOP = loop


def _legacy_loop() -> asyncio.AbstractEventLoop:
    """One persistent loop on a daemon thread for sync callers when the app loop is not running (CLI, tests), so
    loop-bound state (clients, tasks) stays consistent across calls."""
    global _legacy
    with _legacy_lock:
        if _legacy is None or not _legacy[0].is_running():
            loop = asyncio.new_event_loop()
            t = threading.Thread(target=loop.run_forever, name="kai-legacy-loop", daemon=True)
            t.start()
            _legacy = (loop, t)
        return _legacy[0]


def run_sync(coro: Awaitable[T], timeout: float | None = None) -> T:
    """TEMPORARY: let a sync caller (worker thread / CLI / not-yet-migrated code) run a coroutine on the app loop, or
    on the legacy loop when there is none. Calling it from inside a running loop would deadlock, so it raises."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("run_sync called from the event loop; await the coroutine instead")
    loop = _APP_LOOP if _APP_LOOP is not None and _APP_LOOP.is_running() else _legacy_loop()

    fut: ConcurrentFuture[T] = ConcurrentFuture()

    async def _wrap() -> None:
        try:
            res = await coro
            if not fut.done():
                fut.set_result(res)
        except BaseException as exc:
            if not fut.done():
                fut.set_exception(exc)
            # Do not re-raise BaseException (e.g. KeyboardInterrupt) into loop.run_forever(),
            # which would abruptly kill the background thread.
            return

    loop.call_soon_threadsafe(loop.create_task, _wrap())
    try:
        return fut.result(timeout)
    except BaseException:
        fut.cancel()
        raise


def dual(fn: Callable[..., Awaitable[T]]) -> Callable[..., Any]:
    """TEMPORARY migration decorator for an `async def`. From async code it returns the coroutine (`await x()`); from a
    plain thread it blocks and returns the value, so not-yet-migrated sync callers keep working. Remove the decorator
    once every caller awaits (a lint/grep gate counts remaining uses)."""
    if not inspect.iscoroutinefunction(fn):
        raise TypeError("dual expects an async def")

    @functools.wraps(fn)
    def wrapper(*a: Any, **k: Any) -> Any:
        coro = fn(*a, **k)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return run_sync(coro)
        return coro
    wrapper.__dual__ = True  # type: ignore[attr-defined]
    return wrapper


class _DualStream:
    """Async generator usable as `async for` (async callers) or plain `for` / `next()` / `close()` (legacy sync callers)."""

    def __init__(self, agen: Any):
        self._agen = agen
        self._sync_iter = None

    def __aiter__(self):
        return self._agen.__aiter__()

    def __anext__(self):
        return self._agen.__anext__()

    async def aclose(self):
        return await self._agen.aclose()

    def _sync_gen(self):
        try:
            while True:
                try:
                    yield run_sync(self._agen.__anext__())
                except StopAsyncIteration:
                    return
        finally:
            run_sync(self._agen.aclose())

    def __iter__(self):
        if self._sync_iter is None:
            self._sync_iter = self._sync_gen()
        return self

    def __next__(self):
        if self._sync_iter is None:
            self._sync_iter = self._sync_gen()
        return next(self._sync_iter)

    def close(self):
        if self._sync_iter is not None:
            self._sync_iter.close()
        else:
            run_sync(self._agen.aclose())


def dual_stream(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Like `dual` for an `async def` generator (`yield`)."""
    @functools.wraps(fn)
    def wrapper(*a: Any, **k: Any) -> _DualStream:
        return _DualStream(fn(*a, **k))
    wrapper.__dual__ = True  # type: ignore[attr-defined]
    return wrapper
