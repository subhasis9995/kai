"""Managed llama.cpp `llama-server`: one model at a time (VRAM), localhost only, our own child process only.

Async-native: the child is an asyncio subprocess (output goes to the log file), readiness is polled with async HTTP,
and every path that leaves the child running unowned (cancel, timeout, failed load) kills and reaps it. Public methods
are `@aio.dual` for not-yet-migrated sync callers (they run on the app/legacy loop)."""
import asyncio
import atexit
import json
import logging
import socket
import subprocess
import time
import weakref
from pathlib import Path

import httpx
import psutil

from . import aio, net
from .llamacpp import LlamaRuntimeError
from .llm import acall, aw
from .local_models import LocalModels

log = logging.getLogger("kai.llama_server")


def _verify_pid(pid: int, port: int) -> bool:
    """True only if `pid` is a live llama-server process serving on `port` (guards against PID reuse). Blocking."""
    try:
        p = psutil.Process(pid)
        return "llama-server" in p.name().lower() and str(port) in " ".join(p.cmdline())
    except Exception:  # noqa: BLE001 - gone, access denied, psutil missing
        return False


def _kill_pid(pid: int):
    """Terminate a pid, escalating to kill after 10 s. Blocking (runs in a worker thread)."""
    p = psutil.Process(pid)
    p.terminate()
    try:
        p.wait(10)
    except psutil.TimeoutExpired:
        p.kill()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _spawn(cmd, *, stdout, cwd, creationflags=0):
    """Start the child without blocking the loop. stdin is closed; stdout+stderr go to `stdout` (the log file)."""
    kw = {"creationflags": creationflags} if creationflags else {}
    return await asyncio.create_subprocess_exec(*cmd, stdout=stdout, stderr=subprocess.STDOUT,
                                                stdin=subprocess.DEVNULL, cwd=cwd, **kw)


async def _asleep(s: float) -> None:
    await asyncio.sleep(s)


class LlamaServer:
    """`spawn(cmd, stdout=, cwd=, creationflags=)` -> process with `.pid`, `.returncode`, `terminate()`, `kill()` and
    an awaitable `wait()` (asyncio.subprocess.Process contract). `sleep` is an async callable, `clock` monotonic."""

    def __init__(self, binary_fn, models: LocalModels, log_path, client: httpx.AsyncClient | None = None,
                 spawn=_spawn, free_port=_free_port, sleep=_asleep, clock=time.monotonic,
                 verify=_verify_pid, kill_pid=_kill_pid):
        self._binary, self.models, self.log_path = binary_fn, models, Path(log_path)
        self._client = client
        self._spawn, self._free_port, self._sleep, self._clock = spawn, free_port, sleep, clock
        self._verify, self._kill_pid = verify, kill_pid
        self.state_path = self.log_path.with_name("llama-server.json")
        self.adopted = None      # a llama-server started by the other app process (web and worker share one)
        self._locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
        self.proc = None
        self.model = self.port = self.ctx = None
        atexit.register(self._atexit)

    @property
    def client(self) -> httpx.AsyncClient:
        return self._client or net.client()

    def _lock(self) -> asyncio.Lock:
        """One lock per running loop (never built in __init__). Public methods take it; internals assume it is held."""
        loop = asyncio.get_running_loop()
        lk = self._locks.get(loop)
        if lk is None:
            lk = self._locks[loop] = asyncio.Lock()
        return lk

    def _atexit(self):
        """Interpreter exit: no loop is running, so kill our child by pid (blocking is fine here)."""
        p = self.proc
        if p is not None and p.returncode is None:
            try:
                self._kill_pid(p.pid)
            except Exception:  # noqa: BLE001 - already gone
                log.debug("atexit kill failed", exc_info=True)

    # ---------------------------------------------------------------- status
    def _running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    async def _alive(self) -> bool:
        if self._running():
            return True
        return await self._adopt()

    def _info(self):
        if self._running():
            return {"pid": self.proc.pid, "port": self.port, "model": self.model, "ctx": self.ctx}
        return self.adopted

    async def _adopt(self) -> bool:
        """Reuse a server another process started, if the state file is fresh and the pid checks out."""
        if self.adopted and await acall(self._verify, self.adopted["pid"], self.adopted["port"]):
            return True
        self.adopted = None
        st = await aio.run_blocking(self._read_state)
        if not st:
            return False
        if not await acall(self._verify, st["pid"], st["port"]):
            await aio.run_blocking(lambda: self.state_path.unlink(missing_ok=True))            # stale
            return False
        try:
            r = await self.client.get(f"http://127.0.0.1:{st['port']}/health", timeout=3)
            if r.status_code != 200:
                return False
        except httpx.HTTPError:
            return False
        self.adopted = st
        return True

    def _read_state(self):
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write_state(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({"pid": self.proc.pid, "port": self.port, "model": self.model,
                                               "ctx": self.ctx}), encoding="utf-8")

    def log_tail(self, n: int = 40) -> list[str]:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
        except OSError:
            return []

    @aio.dual
    async def status(self) -> dict:
        i = self._info() if await self._alive() else None
        tail = await aio.run_blocking(self.log_tail)
        return {"running": bool(i), "model": i["model"] if i else None, "port": i["port"] if i else None,
                "pid": i["pid"] if i else None, "ctx": i["ctx"] if i else None,
                "base_url": f"http://127.0.0.1:{i['port']}" if i else None, "log_tail": tail}

    # ------------------------------------------------------------- lifecycle
    @aio.dual
    async def start(self, model: str, ctx: int = 8192, ngl: int = 99, timeout: float = 180.0) -> str:  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
        """Start (or replace) the server and wait until `/health` answers. Cancelling or timing out kills the child."""
        async with self._lock():
            return await self._start(model, ctx, ngl, timeout)

    def _open_log(self):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        return open(self.log_path, "wb")

    async def _start(self, model, ctx, ngl, timeout) -> str:  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
        exe = self._binary()
        if exe is None:
            raise LlamaRuntimeError("the llama.cpp runtime is not installed: install it first "
                                    "(Settings -> Models -> Direct)", retryable=False)
        path = await aio.run_blocking(self.models.path_of, model)   # validates the name; raises before anything is spawned
        await self._stop()
        port = self._free_port()
        cmd = [str(exe), "-m", str(path), "--host", "127.0.0.1", "--port", str(port), "-c", str(ctx),
               "-ngl", str(ngl), "--jinja", "--no-webui"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        logf = await aio.run_blocking(self._open_log)
        try:
            self.proc = await aw(self._spawn(cmd, stdout=logf, cwd=str(Path(exe).parent), creationflags=flags))
        except OSError as e:
            raise LlamaRuntimeError(f"cannot start llama-server: {e}", retryable=False, cause=e) from e
        finally:
            await aio.run_blocking(logf.close)                       # the child holds its own handle
        self.model, self.port, self.ctx = model, port, ctx
        try:
            await self._wait_ready(port, timeout)
        except BaseException:                                        # timeout, crash, cancel: never leave an orphan
            await asyncio.shield(self._stop())
            raise
        return f"http://127.0.0.1:{port}"

    async def _wait_ready(self, port: int, timeout: float):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
        deadline = self._clock() + timeout
        while True:
            if not self._running():
                tail = "\n".join(await aio.run_blocking(self.log_tail, 15))
                self._reset()
                raise LlamaRuntimeError(f"llama-server exited while loading the model:\n{tail}", retryable=False)
            try:
                r = await self.client.get(f"http://127.0.0.1:{port}/health", timeout=2)
                if r.status_code == 200:
                    await aio.run_blocking(self._write_state)
                    return
            except httpx.HTTPError:
                pass                                                 # not listening yet
            if self._clock() >= deadline:
                raise LlamaRuntimeError(f"llama-server did not become ready within {timeout:.0f}s", retryable=True)
            await aw(self._sleep(0.5))

    @aio.dual
    async def ensure(self, model: str, ctx: int | None = None) -> str:
        """Base URL of a server running `model`; starts, swaps or restarts as needed (serialised per loop)."""
        async with self._lock():
            i = self._info() if await self._alive() else None
            if i and i["model"] == model and (ctx is None or ctx == i["ctx"]):
                return f"http://127.0.0.1:{i['port']}"
            return await self._start(model, ctx or (i or {}).get("ctx") or 8192, 99, 180.0)

    def _reset(self):
        self.proc, self.model, self.port, self.ctx = None, None, None, None

    @aio.dual
    async def stop(self, grace: float = 10.0):
        """Terminate OUR child process only (never a process found by name). Escalates to kill after `grace`."""
        async with self._lock():
            await self._stop(grace)

    async def _stop(self, grace: float = 10.0):
        p = self.proc
        if p is None:
            a = self.adopted or await aio.run_blocking(self._read_state)   # another process's server (even mid-load)
            self.adopted = None
            if a and await acall(self._verify, a["pid"], a["port"]):
                await acall(self._kill_pid, a["pid"])          # only after checking it really is that llama-server
            await aio.run_blocking(lambda: self.state_path.unlink(missing_ok=True))
            return
        try:
            if p.returncode is None:
                try:
                    p.terminate()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(p.wait(), grace)
                except TimeoutError:
                    log.warning("llama-server ignored terminate for %ss; killing", grace)
                    try:
                        p.kill()
                    except ProcessLookupError:
                        pass
                    try:
                        await asyncio.wait_for(p.wait(), 5)
                    except TimeoutError:
                        log.warning("llama-server pid=%s did not exit after kill", p.pid)
        finally:
            self._reset()
            await aio.run_blocking(lambda: self.state_path.unlink(missing_ok=True))
