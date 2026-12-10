"""Computer service (A-CP3..CP7): commands with saved receipts, background jobs, host-side package installs.

Sandboxed code has no network, so packages are installed on the host from PyPI as wheels only (no setup.py runs on
the host) into the workspace `.pkgs` folder, which the sandbox then reads.

Async: `run` is `@aio.dual` (the Settings self-test still calls it from sync code); everything else is plain async.
Background jobs are asyncio tasks under a TaskSupervisor: `stop_job` / `aclose` cancel them and the child process tree
is killed before the task ends."""
import asyncio
import datetime
import logging
import queue
import re
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path

from .. import aio
from ..errors import Conflict, NotFound, Timeout, Validation
from ..paths import state_dir
from . import winproc
from .backends import default_backends
from .base import Sandbox
from .tools import register_computer_tools
from .workspace import Workspace

log = logging.getLogger("kai.computer")
SCHEMA = """
create table if not exists computer_cmd(
  id integer primary key autoincrement, ts text not null, command text not null, cwd text not null default '',
  exit_code integer, backend text, duration_ms integer, timed_out integer not null default 0,
  stdout_tail text not null default '', stderr_tail text not null default '', job text);
"""
PKG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}(\[[A-Za-z0-9,_-]+\])?(==[A-Za-z0-9.!+*_-]{1,30})?$")
TAIL = 4000
MAX_JOBS = 3


def _now():
    return datetime.datetime.now(datetime.UTC).isoformat()


class Job:
    def __init__(self, jid, command):
        self.id, self.command, self.started = jid, command, time.time()
        self.cancel = threading.Event()          # read by the process supervisor thread, so a thread-safe flag
        self.stdin_q: queue.Queue | None = None  # fed by write_job, drained by the supervisor's stdin writer
        self.out: list[tuple[str, str]] = []
        self.status, self.exit_code, self.task, self.result = "running", None, None, None
        self._lock = threading.Lock()            # tiny non-awaiting critical section (output from the reader threads)

    def on_output(self, stream, chunk: bytes):
        with self._lock:
            self.out.append((stream, chunk.decode("utf-8", errors="replace")))
            if len(self.out) > 2000:
                self.out = self.out[-1500:]

    def output_since(self, n: int):
        with self._lock:
            return self.out[n:], len(self.out)


class Computer:
    def __init__(self, store, sandbox: Sandbox, audit=None):
        self.st, self.sb, self.audit = store, sandbox, audit
        self.ws: Workspace = sandbox.ws
        self.jobs: dict[str, Job] = {}
        self._sup = aio.TaskSupervisor("computer-jobs")
        store.conn.executescript(SCHEMA)

    def isolated(self) -> bool:
        return getattr(self.sb, "isolated", lambda: False)()

    # ---- status
    @aio.dual
    async def status(self) -> dict:
        s = await self.sb.status()
        s["jobs"] = [{"id": j.id, "command": j.command, "status": j.status} for j in self.jobs.values()]
        return s

    # ---- commands
    @aio.dual
    async def run(self, command, cwd="", timeout=60) -> dict:  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        res = await self.sb.run(command, cwd=cwd, timeout=timeout)
        return self._save(command if isinstance(command, str) else " ".join(command), cwd, res)

    def _save(self, command, cwd, res, job=None) -> dict:
        with self.st.conn:
            cur = self.st.conn.execute(
                "insert into computer_cmd(ts,command,cwd,exit_code,backend,duration_ms,timed_out,stdout_tail,stderr_tail,job)"
                " values(?,?,?,?,?,?,?,?,?,?)",
                (_now(), command[:500], cwd, res.exit_code, res.backend, res.duration_ms, int(res.timed_out),
                 res.stdout[-TAIL:], res.stderr[-TAIL:], job))
        return {"id": cur.lastrowid, "exit_code": res.exit_code, "ok": res.ok, "stdout": res.stdout, "stderr": res.stderr,
                "timed_out": res.timed_out, "truncated": res.truncated, "duration_ms": res.duration_ms, "backend": res.backend}

    def history(self, limit=50) -> list[dict]:
        return [dict(r) for r in self.st.conn.execute("select * from computer_cmd order by id desc limit ?", (limit,))]

    # ---- background jobs (streamed output, Stop)
    @aio.dual
    async def start_job(self, command, cwd="", timeout=600, interactive=False) -> dict:  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        if sum(1 for j in self.jobs.values() if j.status == "running") >= MAX_JOBS:
            raise Conflict(f"{MAX_JOBS} jobs are already running", "Wait for one or stop it")
        await self.sb.backend()   # fail fast when there is no backend
        job = Job(uuid.uuid4().hex[:10], command if isinstance(command, str) else " ".join(command))
        self.jobs[job.id] = job
        if interactive:
            job.stdin_q = queue.Queue()

        async def work():
            try:
                res = await self.sb.run(command, cwd=cwd, timeout=timeout, on_output=job.on_output, cancel=job.cancel,
                                        stdin_q=job.stdin_q)
                job.result, job.exit_code = res, res.exit_code
                job.status = "stopped" if job.cancel.is_set() else "timeout" if res.timed_out else "done" if res.ok else "failed"
                self._save(job.command, cwd, res, job.id)
            except asyncio.CancelledError:
                job.status = "stopped"    # shutdown / task cancel: the supervisor already killed the child tree
                raise
            except Exception:  # noqa: BLE001 - a job always ends in a recorded state
                log.exception("job %s crashed", job.id)
                job.status = "failed"
        job.task = self._sup.spawn(work(), name=f"sandbox-job-{job.id}")
        return self.job_info(job.id)

    def _job(self, jid) -> Job:
        j = self.jobs.get(jid)
        if j is None:
            raise NotFound(f"no such job: {jid}")
        return j

    def job_info(self, jid, since=0) -> dict:
        j = self._job(jid)
        chunks, n = j.output_since(since)
        return {"id": j.id, "command": j.command, "status": j.status, "exit_code": j.exit_code, "next": n,
                "output": [{"stream": s, "text": t} for s, t in chunks]}

    def write_job(self, jid, text: str) -> dict:
        """Send keyboard input to an interactive job (a Python/Node REPL). The human's terminal uses this."""
        j = self._job(jid)
        if j.stdin_q is None or j.status != "running":
            raise Conflict("this job does not accept input", "Start it as an interactive terminal")
        if len(text) > 10_000:
            raise Validation("input is too long")
        j.stdin_q.put(text.encode("utf-8"))
        return {"ok": True}

    @aio.dual
    async def stop_job(self, jid) -> dict:
        """Stop a job (kills its process tree) and wait up to 8s for it to be recorded as stopped."""
        j = self._job(jid)
        j.cancel.set()
        if j.task is not None and not j.task.done():
            await asyncio.wait({j.task}, timeout=8)
        return self.job_info(jid)

    def stop_all(self):
        """Flag every job to stop (non-blocking; safe from sync shutdown code)."""
        for j in self.jobs.values():
            j.cancel.set()

    # ---- host-side installs
    @aio.dual
    async def install(self, packages: list[str], timeout=240) -> dict:  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        if not packages or len(packages) > 10:
            raise Validation("give 1 to 10 package names")
        for p in packages:
            if not PKG.match(p):
                raise Validation(f"not a valid package name: {p!r}", "Use a plain PyPI name, optionally ==version")
        target = self.ws.base / ".pkgs"
        await aio.run_blocking(lambda: target.mkdir(exist_ok=True))
        cmd = [sys.executable, "-m", "pip", "install", "--target", str(target), "--only-binary", ":all:",
               "--disable-pip-version-check", "--no-input", "--quiet", *packages]
        if (await winproc.run_hidden([sys.executable, "-m", "pip", "--version"], 60)).returncode != 0:
            uv = await self._uv()
            cmd = [uv, "pip", "install", "--python", sys.executable, "--target", str(target), "--only-binary", ":all:", "--quiet",
                   *packages] if uv else None
        if cmd is None:
            raise Validation("pip is not available", "Install pip or uv")
        t0 = time.monotonic()
        try:
            r = await winproc.run_hidden(cmd, timeout)
        except Timeout as e:
            raise Timeout("package install timed out") from e
        ok = r.returncode == 0
        if ok:
            await self.sb.refresh_access(".pkgs")   # pip moves files in from a temp folder: give the sandbox access to them
        if self.audit:
            self.audit.record("system", "sandbox.install", ",".join(p.split("==")[0] for p in packages)[:60],
                              "ok" if ok else "fail", None if ok else "PROVIDER_DOWN", (time.monotonic() - t0) * 1000,
                              {"count": len(packages)})
        return {"ok": ok, "packages": packages, "output": (r.stdout + r.stderr)[-1500:]}

    @staticmethod
    async def _uv():
        return await aio.run_blocking(shutil.which, "uv")

    def shutdown(self):
        """Sync shutdown hook: flag jobs to stop. Use `aclose()` from async code to also wait for them."""
        self.stop_all()

    async def aclose(self):
        """Stop every job and wait for the tasks to end (no child process or task left)."""
        self.stop_all()
        await self._sup.cancel_all()


def build_computer(svc, root=None) -> Computer:
    """Composition: workspace + backends + service + registry tools. Lazy: nothing runs until the first command."""
    home = Path(root) if root else state_dir(svc.cfg.home) / "data" / "sandbox"
    ws = Workspace(home / "workspace", quota=int(svc.st.get_setting("sandbox.quota_mb", 2048)) * 1024 * 1024)
    sb = Sandbox(ws, default_backends(), prefer=svc.st.get_setting("sandbox.backend", None), audit=svc.audit)
    comp = Computer(svc.st, sb, svc.audit)
    register_computer_tools(svc.hands.registry, comp)
    return comp
