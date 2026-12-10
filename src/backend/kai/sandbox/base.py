"""Sandbox facade (A-CP1): Workspace + a backend that runs commands in isolation. No Docker.

Backends (default order): appcontainer (kernel-enforced: no network, workspace-only files), restricted (Job Object
limits only; weaker, labelled as such). Commands are argv lists (no shell), the first token must be allowlisted.

All entry points are `async def`: process supervision and filesystem work run through `aio.run_blocking` / the
backend's own async process API, and cancelling a call kills the child tree (see winproc.arun_process)."""
import asyncio
import logging
import os
import shlex
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import aio
from ..errors import SandboxUnavailable, Validation
from .workspace import Workspace

log = logging.getLogger("kai.sandbox")
ALLOWED = ("python", "python3", "py", "node", "git")
MAX_TIMEOUT = 600


@dataclass
class RunResult:
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    truncated: bool = False
    backend: str = ""
    argv: list = field(default_factory=list)

    @property
    def ok(self):
        return self.exit_code == 0 and not self.timed_out


def base_python() -> str:
    """The real interpreter behind a venv (the venv's python.exe is only a launcher and lives elsewhere)."""
    return getattr(sys, "_base_executable", None) or sys.executable


def resolve_binary(name: str) -> str:
    n = name.lower().removesuffix(".exe")
    if n not in ALLOWED:
        raise Validation(f"'{name}' is not allowed in the sandbox", f"Allowed programs: {', '.join(ALLOWED)}")
    if n in ("python", "python3", "py"):
        return base_python()
    found = shutil.which(n)
    if not found:
        raise SandboxUnavailable(f"{n} is not installed on this PC")
    return found


def parse_command(command: str | list) -> list[str]:
    argv = list(command) if isinstance(command, (list, tuple)) else shlex.split(command, posix=False)
    argv = [a[1:-1] if len(a) > 1 and a[0] == a[-1] and a[0] in "\"'" else a for a in argv]
    if not argv:
        raise Validation("empty command")
    if any(ch in argv[0] for ch in "|&;<>`$"):
        raise Validation("shell syntax is not supported", "Run one program with arguments, e.g. python script.py")
    return argv


def scrub_env(ws_root: Path, extra_path: list[str] | None = None) -> dict:
    tmp = ws_root / ".tmp"
    tmp.mkdir(exist_ok=True)
    keep = {"SystemRoot": os.environ.get("SystemRoot", r"C:\Windows"), "COMSPEC": os.environ.get("COMSPEC", ""),
            "PATHEXT": os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD"),
            # AppContainer process creation fails (error 203) without LOCALAPPDATA; the value grants no access
            "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", str(ws_root))}
    path = os.pathsep.join((extra_path or []) + [os.path.join(keep["SystemRoot"], "System32")])
    return {**{k: v for k, v in keep.items() if v}, "PATH": path, "TEMP": str(tmp), "TMP": str(tmp), "HOME": str(ws_root),
            "USERPROFILE": str(ws_root), "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1", "PYTHONPATH": str(ws_root / ".pkgs")}


class Backend:
    name = "base"
    isolation = "none"      # kernel | process
    network = False

    async def available(self) -> tuple[bool, str]:
        return False, "not implemented"

    async def prepare(self, ws: Workspace, runtime_dirs: list[Path]):
        """One-time setup (ACL grants...). Must be idempotent."""

    def python_exe(self, ws: Workspace) -> str:
        return base_python()

    async def refresh_access(self, path: Path):
        """Files created by the host (moved from a temp folder) may not inherit the sandbox ACL: re-apply it."""

    async def run(self, argv, ws: Workspace, cwd: Path, timeout: float, env: dict, max_output: int, memory_mb: int,  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
                  processes: int, on_output=None, cancel=None, stdin_q=None) -> RunResult:
        raise NotImplementedError

    async def info(self) -> dict:
        ok, why = await self.available()
        return {"name": self.name, "available": ok, "reason": why, "isolation": self.isolation, "network": self.network}


class Sandbox:
    def __init__(self, workspace: Workspace, backends: list[Backend], prefer: str | None = None, audit=None,
                 memory_mb=512, processes=16, max_output=1_000_000):
        self.ws, self.audit = workspace, audit
        self.memory_mb, self.processes, self.max_output = memory_mb, processes, max_output
        ordered = sorted(backends, key=lambda b: (b.name != prefer,)) if prefer else list(backends)
        self.backends = ordered
        self._active: Backend | None = None
        self._lock: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None   # per running loop, created lazily

    def _prep_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock[0] is not loop:
            self._lock = (loop, asyncio.Lock())
        return self._lock[1]

    def isolated(self) -> bool:
        """H-S1: True only when the active backend is kernel isolated without network. Unknown (not picked yet) = False."""
        b = self._active
        return bool(b is not None and getattr(b, "isolation", "") == "kernel" and not getattr(b, "network", True))


    @aio.dual
    async def backend(self) -> Backend:
        """The active backend; the first call picks and prepares one (ACL grants, runtime copy) off the loop."""
        if self._active is None:
            async with self._prep_lock():
                if self._active is None:
                    for b in self.backends:
                        ok, why = await b.available()
                        if ok:
                            try:
                                await b.prepare(self.ws, [Path(base_python()).parent])
                            except Exception as e:  # noqa: BLE001 - try the next backend, remember why
                                log.warning("sandbox backend %s prepare failed: %s", b.name, e)
                                continue
                            self._active = b
                            break
                    else:
                        raise SandboxUnavailable("no sandbox backend is available on this PC")
        return self._active

    @aio.dual
    async def refresh_access(self, rel: str = ""):
        b = await self.backend()
        await b.refresh_access(await aio.run_blocking(self.ws.resolve, rel))

    @aio.dual
    async def status(self) -> dict:
        try:
            active = (await self.backend()).name
        except SandboxUnavailable:
            active = None
        return {"active": active, "backends": [await b.info() for b in self.backends],
                "workspace": str(self.ws.base), "used_bytes": await self.ws.aused_bytes(), "quota_bytes": self.ws.quota}

    def _plan(self, b: Backend, command, cwd: str, timeout: float):
        """Blocking part of `run` (path resolution, mkdir, PATH lookups): pure sync, executed on the blocking pool."""
        argv = parse_command(command)
        argv[0] = resolve_binary(argv[0])
        if os.path.basename(argv[0]).lower().startswith("python"):
            argv[0] = b.python_exe(self.ws)    # the backend's own interpreter (AppContainer: private runtime copy)
            if "-I" not in argv[1:3]:
                argv[1:1] = ["-I", "-B"]       # isolated: no user site / PYTHON* env; never write .pyc files
        timeout = max(1.0, min(float(timeout), MAX_TIMEOUT))
        cdir = self.ws.resolve(cwd)
        cdir.mkdir(parents=True, exist_ok=True)
        env = scrub_env(self.ws.base, [str(Path(argv[0]).parent)])
        return argv, cdir, env, timeout

    @aio.dual
    async def run(self, command, cwd: str = "", timeout: float = 60, on_output=None, cancel=None, stdin_q=None) -> RunResult:  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        """Run one allowlisted program in the isolated workspace. `timeout` kills the whole process tree; cancelling the
        awaiting task also kills it, so nothing outlives the call."""
        parse_command(command)              # reject bad commands before any backend is prepared
        b = await self.backend()
        argv, cdir, env, timeout = await aio.run_blocking(self._plan, b, command, cwd, timeout)
        t0 = time.monotonic()
        res = await b.run(argv, self.ws, cdir, timeout, env, self.max_output, self.memory_mb, self.processes, on_output, cancel, stdin_q)
        res.backend, res.argv = b.name, [os.path.basename(argv[0])] + argv[1:]
        if self.audit:
            self.audit.record("system", "sandbox.run", os.path.basename(argv[0]), "ok" if res.ok else "fail",
                              "TIMEOUT" if res.timed_out else None, (time.monotonic() - t0) * 1000,
                              {"exit": res.exit_code, "backend": b.name, "bytes": len(res.stdout) + len(res.stderr)})
        return res
