"""Sandbox backends: AppContainer (kernel isolation) and Restricted (Job Object only). Async: ACL grants use an async
child process, the ctypes bits (profile SID, runtime copy, CreateProcess supervision) run on the blocking pool."""
import logging
import sys
from pathlib import Path

from .. import aio
from . import winproc
from .base import Backend, RunResult
from .runtime import ensure_python_runtime
from .workspace import Workspace

log = logging.getLogger("kai.sandbox.backends")


def _decode(b: bytes) -> str:
    return b.decode("utf-8", errors="replace")


NOISE = ("Failed to find real location of",)   # harmless CPython notice inside an AppContainer


def _clean(stderr: str) -> str:
    nl = chr(10)
    kept = [ln for ln in stderr.splitlines() if not ln.startswith(NOISE)]
    return nl.join(kept) + (nl if kept and stderr.endswith(nl) else "")


def _to_result(sp: winproc.Spawned) -> RunResult:
    return RunResult(sp.exit_code, _decode(sp.stdout), _clean(_decode(sp.stderr)), sp.duration_ms, sp.timed_out, sp.truncated)


class AppContainerBackend(Backend):
    """Windows AppContainer + Job Object. No network capability, filesystem limited to ACL-granted folders."""
    name, isolation, network = "appcontainer", "kernel", False

    def __init__(self, profile="kai.sandbox"):
        self.profile, self._sid, self._sid_text, self._granted = profile, None, None, set()

    async def available(self):
        if sys.platform != "win32":
            return False, "Windows only"
        try:
            await self._ensure_sid()
            return True, "ok"
        except (OSError, winproc.SandboxError) as e:
            return False, str(e)

    async def _ensure_sid(self):
        if self._sid is None:
            self._sid, self._sid_text = await aio.run_blocking(winproc.app_container_sid, self.profile)

    async def prepare(self, ws: Workspace, runtime_dirs):
        await self._ensure_sid()
        self._python = await aio.run_blocking(ensure_python_runtime, ws.base.parent / "runtime" / "python")
        for path, rights in [(ws.base, "M"), (self._python.parent, "RX")] + [(Path(d), "RX") for d in runtime_dirs]:
            key = (str(path), rights)
            if key not in self._granted:
                await winproc.grant(self._sid_text, path, rights)
                self._granted.add(key)

    def python_exe(self, ws):
        return str(getattr(self, "_python", None) or super().python_exe(ws))

    async def refresh_access(self, path):
        await self._ensure_sid()
        await winproc.grant(self._sid_text, path, "M")

    async def run(self, argv, ws, cwd, timeout, env, max_output, memory_mb, processes, on_output=None, cancel=None, stdin_q=None):  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        await self._ensure_sid()
        lim = winproc.Limits(memory_mb=memory_mb, processes=processes, timeout=timeout, max_output=max_output)
        return _to_result(await winproc.arun_process(argv, str(cwd), env, lim, app_sid=self._sid, on_output=on_output,
                                                     cancel=cancel, stdin_q=stdin_q))


class RestrictedBackend(Backend):
    """Fallback: Job Object limits (memory, processes, time, kill-tree) but the normal user token. Weaker; labelled so."""
    name, isolation, network = "restricted", "process", True

    async def available(self):
        return (sys.platform == "win32", "ok" if sys.platform == "win32" else "Windows only")

    async def run(self, argv, ws, cwd, timeout, env, max_output, memory_mb, processes, on_output=None, cancel=None, stdin_q=None):  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        lim = winproc.Limits(memory_mb=memory_mb, processes=processes, timeout=timeout, max_output=max_output)
        return _to_result(await winproc.arun_process(argv, str(cwd), env, lim, app_sid=None, on_output=on_output,
                                                     cancel=cancel, stdin_q=stdin_q))


def default_backends():
    return [AppContainerBackend(), RestrictedBackend()]
