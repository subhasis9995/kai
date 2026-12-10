"""Output folders, folder picker, approvals (chat-only UX) and a read-only file viewer for task output."""
import mimetypes
import os
import sys
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from . import aio
from .api_util import A
from .xcall import xcall

MAX_TEXT = 512 * 1024
_PICK = ("import tkinter as t;from tkinter import filedialog as f;r=t.Tk();r.withdraw();r.attributes('-topmost',1);"
         "print(f.askdirectory(title='Choose output folder', initialdir=%r) or '')")


async def pick_folder(initial="") -> str:
    """Native folder dialog on the machine running the server (it is a local app). '' = cancelled. Runs in a child
    process (tk needs its own main thread); cancelled/timeouts kill the child."""
    r = await aio.run_process([sys.executable, "-c", _PICK % str(initial)], timeout=300)
    out = r.stdout.strip()
    return out.replace("/", "\\") if sys.platform == "win32" else out


def validate_folder(path) -> Path:
    """Absolute path; created if missing; must not be an existing file."""
    p = Path(str(path or "").strip()).expanduser()
    if not str(path or "").strip() or not p.is_absolute():
        raise ValueError("path must be absolute")
    if p.exists() and not p.is_dir():
        raise ValueError("path is a file")
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ValueError(f"cannot create folder: {e}") from e
    return p


def safe_rel(path: str) -> str:
    pp = PurePosixPath((path or "").replace("\\", "/"))
    if not path or pp.is_absolute() or ".." in pp.parts or (pp.parts and ":" in pp.parts[0]):
        raise ValueError("bad path")
    return str(pp)


async def _git(ws, *args, binary=False):
    """Run git without blocking the loop. Binary output round-trips through latin-1."""
    return await aio.run_process(["git", "-C", str(ws), *args], timeout=30, **({"encoding": "latin-1"} if binary else {}))


class TaskFiles:
    """Reads a task's output. Finished tasks live on branch task/<id> (the working tree may be on another
    task's branch), so read from git; while a task is running its files are on disk. All methods are async."""

    def __init__(self, ws: Path, tid: int):
        self.ws, self.branch = Path(ws), f"task/{tid}"

    async def _on_disk(self):
        head = (await _git(self.ws, "rev-parse", "--abbrev-ref", "HEAD")).stdout.strip()
        return head == self.branch

    async def _has_branch(self):
        return (await _git(self.ws, "rev-parse", "--verify", "-q", self.branch)).returncode == 0

    def _disk_list(self, names):
        return sorted(({"path": n, "size": (self.ws / n).stat().st_size} for n in names if (self.ws / n).is_file()),
                      key=lambda d: d["path"])

    async def list(self):
        if not await aio.run_blocking((self.ws / ".git").exists):
            return []
        if await self._on_disk():
            out = (await _git(self.ws, "ls-files", "-co", "--exclude-standard", "-z")).stdout
            return await aio.run_blocking(self._disk_list, [n for n in out.split("\0") if n])
        if not await self._has_branch():
            return []
        out = (await _git(self.ws, "ls-tree", "-r", "-l", "-z", self.branch)).stdout
        rows = []
        for ent in out.split("\0"):
            if not ent:
                continue
            meta, _, name = ent.partition("	")
            size = meta.split()[-1]
            rows.append({"path": name, "size": int(size) if size.isdigit() else 0})
        return sorted(rows, key=lambda d: d["path"])

    def _read_disk(self, rel):
        target = (self.ws / rel).resolve()
        if self.ws.resolve() not in target.parents or not target.is_file():
            raise FileNotFoundError(rel)
        return target.read_bytes()

    async def read(self, rel: str) -> bytes:
        rel = safe_rel(rel)
        if await self._on_disk():
            return await aio.run_blocking(self._read_disk, rel)
        r = await _git(self.ws, "show", f"{self.branch}:{rel}", binary=True)
        if r.returncode != 0:
            raise FileNotFoundError(rel)
        return r.stdout.encode("latin-1")


def _kind(rel: str, data: bytes) -> str:
    mt = mimetypes.guess_type(rel)[0] or ""
    if mt.startswith("image/"):
        return "image"
    if b"\0" in data[:4096]:
        return "binary"
    return "html" if rel.lower().endswith((".html", ".htm")) else "markdown" if rel.lower().endswith((".md", ".markdown")) else "text"


class Folder(BaseModel):
    path: str | None = None


class Decision(BaseModel):
    approve: bool


def make_output_api(store, approvals=None, picker=pick_folder) -> APIRouter:
    r = APIRouter(prefix="/api")

    @r.get("/settings/output")
    async def get_output():
        return {"path": str(await store.a.output_root()), "custom": await store.a.get_setting("output_root") is not None}

    @r.put("/settings/output")
    async def put_output(body: Folder):
        if not body.path:  # reset to default
            await store.a.set_output_root(None)
        else:
            try:
                await store.a.set_output_root(await aio.run_blocking(validate_folder, body.path))
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
        return await get_output()

    @r.post("/fs/pick")
    async def pick(body: Folder | None = None):
        return {"path": await xcall(picker, (body.path if body else "") or str(await store.a.output_root())) or None}

    # ---- approvals (rendered inside chat / task cards; there is no separate approvals page)
    @r.get("/approvals")
    async def pending():
        return {"approvals": await A(approvals).pending() if approvals else []}

    @r.post("/approvals/{aid}")
    async def decide(aid: int, body: Decision):
        if approvals is None:
            raise HTTPException(404, "approvals disabled")
        try:
            await A(approvals).decide(aid, body.approve)
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    # ---- viewer
    async def files(tid):
        if not await store.a.get_task(tid):
            raise HTTPException(404, "task not found")
        return TaskFiles(await store.a.task_workspace(tid), tid)

    @r.get("/tasks/{tid}/files")
    async def tree(tid: int):
        f = await files(tid)
        return {"workspace": str(f.ws), "branch": f.branch, "files": await f.list()}

    @r.get("/tasks/{tid}/file")
    async def file(tid: int, path: str):
        try:
            data = await (await files(tid)).read(path)
        except ValueError:
            raise HTTPException(400, "bad path") from None
        except FileNotFoundError:
            raise HTTPException(404, "file not found") from None
        kind = _kind(path, data)
        out = {"path": path, "size": len(data), "kind": kind}
        if kind in ("text", "markdown", "html"):
            out["truncated"] = len(data) > MAX_TEXT
            out["content"] = data[:MAX_TEXT].decode("utf-8", errors="replace")
        return out

    @r.get("/tasks/{tid}/raw")
    async def raw(tid: int, path: str):
        try:
            data = await (await files(tid)).read(path)
        except ValueError:
            raise HTTPException(400, "bad path") from None
        except FileNotFoundError:
            raise HTTPException(404, "file not found") from None
        mt = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if mt in ("text/html", "image/svg+xml"):  # never let task output run scripts on our origin
            hdr = {"Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"}
        else:
            hdr = {"Content-Security-Policy": "sandbox"}
        return Response(data, media_type=mt, headers={**hdr, "X-Content-Type-Options": "nosniff"})

    @r.post("/tasks/{tid}/open-folder")
    async def open_folder(tid: int):
        ws = (await files(tid)).ws
        if sys.platform == "win32" and await aio.run_blocking(ws.exists):
            await aio.run_blocking(os.startfile, str(ws))  # noqa: S606 - local single-user app
        return {"ok": True}

    return r
