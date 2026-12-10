"""Agent tools for the computer (A-CP7). Risk: running code and writing files are local; deleting many files is
DESTRUCTIVE (reviewed); package installs use the network on the host, so a tainted run must ask first."""

from pydantic import BaseModel, Field

from .. import aio
from ..tools_registry import Risk, Tool, ToolRegistry, Untrusted

DELETE_REVIEW_THRESHOLD = 20


class Empty(BaseModel):
    pass


class Run(BaseModel):
    command: str
    cwd: str = ""
    timeout: float = Field(60, ge=1, le=600)


class PathArg(BaseModel):
    path: str = ""


class Write(BaseModel):
    path: str
    content: str = Field(max_length=1_000_000)


class Delete(BaseModel):
    path: str
    recursive: bool = False


class Install(BaseModel):
    packages: list[str]


class JobStart(BaseModel):
    command: str
    cwd: str = ""
    timeout: float = Field(600, ge=1, le=600)


class JobId(BaseModel):
    job_id: str
    since: int = 0


def _fmt_run(r: dict) -> str:
    head = f"exit {r['exit_code']}" + (" (timed out)" if r["timed_out"] else "") + f" in {r['duration_ms']} ms [{r['backend']}]"
    return "\n".join(p for p in (head, r["stdout"].rstrip(), ("stderr: " + r["stderr"].rstrip()) if r["stderr"].strip() else "") if p)


def register_computer_tools(reg: ToolRegistry, computer) -> list[str]:
    ws = computer.ws

    def unisolated_tags(_a):
        return () if getattr(computer, "isolated", lambda: False)() else ("unisolated", "network")

    def delete_risk(a: dict) -> Risk:
        try:
            n = ws.count(a["path"])
        except Exception:  # noqa: BLE001 - unknown path: let the handler report it
            return Risk.WRITE_LOCAL
        return Risk.DESTRUCTIVE if n > DELETE_REVIEW_THRESHOLD else Risk.WRITE_LOCAL

    @aio.dual
    async def status():
        s = await computer.status()
        return (
            f"backend: {s['active']} ({'kernel-isolated, no network' if s['active'] == 'appcontainer' else 'NOT isolated: runs with your account and network'}); "
            f"workspace {s['used_bytes']} of {s['quota_bytes']} bytes; running jobs: {len([j for j in s['jobs'] if j['status'] == 'running'])}"
        )

    @aio.dual
    async def run(command, cwd="", timeout=60):  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        return Untrusted("computer", _fmt_run(await computer.run(command, cwd, timeout)))

    @aio.dual
    async def list_(path=""):
        rows = await ws.alist(path)
        return "\n".join(f"{'[dir] ' if r['dir'] else ''}{r['path']}  {r['size']}b" for r in rows) or "(empty)"

    @aio.dual
    async def read(path):
        text, trunc = await ws.aread_text(path)
        return Untrusted("computer", text + ("\n…[truncated]" if trunc else ""))

    @aio.dual
    async def write(path, content):
        await ws.awrite_text(path, content)
        return f"wrote {len(content)} characters to {path}"

    @aio.dual
    async def mkdir(path):
        await ws.amkdir(path)
        return f"created {path}"

    @aio.dual
    async def delete(path, recursive=False):
        await ws.adelete(path, recursive)
        return f"deleted {path}"

    @aio.dual
    async def install(packages):
        r = await computer.install(packages)
        return ("installed: " if r["ok"] else "install failed: ") + ", ".join(packages) + ("" if r["ok"] else "\n" + r["output"])

    @aio.dual
    async def job_start(command, cwd="", timeout=600):  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
        j = await computer.start_job(command, cwd, timeout)
        return f"job {j['id']} started"

    @aio.dual
    async def job_status(job_id, since=0):
        j = computer.job_info(job_id, since)
        return Untrusted("computer", f"{j['status']} exit={j['exit_code']} next={j['next']}\n" + "".join(o["text"] for o in j["output"]))

    @aio.dual
    async def job_stop(job_id):
        return f"job {job_id} {(await computer.stop_job(job_id))['status']}"

    T = Tool
    tools = [
        T("computer_status", "Show the sandbox container backend environment and resource usage.", Empty, Risk.READ, status),
        T(
            "computer_run",
            "Run ONE program in the isolated workspace (python, node or git; no shell, no network).",
            Run,
            Risk.WRITE_LOCAL,
            run,
            untrusted_output=True,
            tags_fn=unisolated_tags,
        ),
        T("computer_list", "List files in a workspace folder.", PathArg, Risk.READ, list_),
        T("computer_read", "Read a text file from the workspace.", PathArg, Risk.READ, read, untrusted_output=True),
        T("computer_write", "Create or replace a text file in the workspace.", Write, Risk.WRITE_LOCAL, write),
        T("computer_mkdir", "Create a folder in the workspace.", PathArg, Risk.WRITE_LOCAL, mkdir),
        T("computer_delete", "Delete a workspace file or folder (large deletions ask the user first).", Delete, Risk.WRITE_LOCAL, delete, risk_fn=delete_risk),
        T(
            "computer_install",
            "Install Python packages (wheels from PyPI) for sandboxed code to import.",
            Install,
            Risk.WRITE_LOCAL,
            install,
            tags=("network",),
        ),
        T("computer_job_start", "Start a long-running command in the background.", JobStart, Risk.WRITE_LOCAL, job_start, tags_fn=unisolated_tags),
        T("computer_job_status", "Read a background job's status and new output.", JobId, Risk.READ, job_status, untrusted_output=True),
        T("computer_job_stop", "Stop a background job.", JobId, Risk.WRITE_LOCAL, job_stop),
    ]
    for t in tools:
        reg.register(t, replace=True)
    return [t.name for t in tools]
