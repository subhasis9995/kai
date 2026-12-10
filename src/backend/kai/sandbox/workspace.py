"""Agent workspace (A-CP2): one persistent folder the agent may read and write. Everything else is out of reach.

Rejects traversal, absolute paths, drive letters, UNC, alternate data streams, Windows device names and any path
component that is a symlink or junction. Enforces a byte quota."""
from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

from .. import aio
from ..errors import Conflict, NotFound, Quota, Validation

DEFAULT_QUOTA = 2 * 1024 ** 3
MAX_READ = 1_000_000
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
BAD_CHARS = re.compile(r'[<>"|?*\x00-\x1f]')


def _is_reparse(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(p):
            return True
        st = p.lstat()
        return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))
    except OSError:
        return False


class Workspace:
    def __init__(self, root, quota=DEFAULT_QUOTA):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.base = self.root.resolve()
        self.quota = quota

    # ---- path safety
    def resolve(self, rel: str = "") -> Path:
        rel = (rel or "").replace("\\", "/")
        if rel in ("", ".", "/"):
            return self.base
        if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or rel.startswith("//"):
            raise Validation("path must be relative to the workspace")
        if BAD_CHARS.search(rel) or ":" in rel:
            raise Validation("path contains characters that are not allowed")
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        cur = self.base
        for part in parts:
            if part == "..":
                raise Validation("path may not go up out of the workspace")
            name = part.rstrip(" .")
            if name != part or not name or name.split(".")[0].lower() in RESERVED:
                raise Validation(f"name not allowed: {part!r}")
            cur = cur / part
            if cur.exists() and _is_reparse(cur):
                raise Validation("links are not allowed in the workspace")
        out = cur.resolve()
        if out != self.base and self.base not in out.parents:
            raise Validation("path escapes the workspace")
        return out

    def rel(self, p: Path) -> str:
        return p.resolve().relative_to(self.base).as_posix()

    # ---- usage
    def used_bytes(self) -> int:
        total = 0
        for dp, _, files in os.walk(self.base):
            for f in files:
                try:
                    total += os.lstat(os.path.join(dp, f)).st_size
                except OSError:
                    continue
        return total

    def _check_quota(self, extra: int, replacing: int = 0):
        if self.used_bytes() - replacing + extra > self.quota:
            raise Quota("workspace is full", f"The workspace limit is {self.quota // 1024 ** 2} MB. Delete files first.")

    # ---- operations
    def list(self, rel: str = "") -> list[dict]:
        d = self.resolve(rel)
        if not d.exists():
            raise NotFound(f"no such folder: {rel}")
        if not d.is_dir():
            raise Validation("not a folder")
        out = []
        for e in sorted(d.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
            if _is_reparse(e):
                continue
            st = e.stat()
            out.append({"name": e.name, "path": self.rel(e), "dir": e.is_dir(), "size": 0 if e.is_dir() else st.st_size,
                        "mtime": int(st.st_mtime)})
        return out

    def read_bytes(self, rel: str, limit: int = MAX_READ) -> tuple[bytes, bool]:
        p = self.resolve(rel)
        if not p.is_file():
            raise NotFound(f"no such file: {rel}")
        with open(p, "rb") as f:
            data = f.read(limit + 1)
        return data[:limit], len(data) > limit

    def read_text(self, rel: str, limit: int = MAX_READ) -> tuple[str, bool]:
        data, trunc = self.read_bytes(rel, limit)
        return data.decode("utf-8", errors="replace"), trunc

    def write_bytes(self, rel: str, data: bytes):
        p = self.resolve(rel)
        if p == self.base or p.is_dir():
            raise Validation("that is a folder")
        self._check_quota(len(data), p.stat().st_size if p.exists() else 0)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".kai-tmp")
        tmp.write_bytes(data)
        os.replace(tmp, p)

    def write_text(self, rel: str, text: str):
        self.write_bytes(rel, text.encode("utf-8"))

    def mkdir(self, rel: str):
        p = self.resolve(rel)
        if p.exists() and not p.is_dir():
            raise Conflict("a file with that name exists")
        p.mkdir(parents=True, exist_ok=True)

    def count(self, rel: str) -> int:
        p = self.resolve(rel)
        if p.is_file():
            return 1
        return sum(len(fs) for _, _, fs in os.walk(p)) if p.exists() else 0

    def delete(self, rel: str, recursive=False):
        p = self.resolve(rel)
        if p == self.base:
            raise Validation("cannot delete the workspace itself")
        if not p.exists():
            raise NotFound(f"no such path: {rel}")
        if p.is_dir():
            if not recursive and any(p.iterdir()):
                raise Conflict("folder is not empty", "Set recursive to delete its contents")
            shutil.rmtree(p)
        else:
            p.unlink()

    def copy_in(self, src: Path, rel: str) -> str:
        """Copy a file from outside (e.g. Documents) into the workspace."""
        src = Path(src)
        if not src.is_file():
            raise NotFound("source file not found")
        data = src.read_bytes()
        self.write_bytes(rel, data)
        return self.rel(self.resolve(rel))

    def copy_out(self, rel: str, dst: Path) -> Path:
        data, trunc = self.read_bytes(rel, limit=64 * 1024 ** 2)
        if trunc:
            raise Quota("file is too large to export")
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        return dst


    # ---- async twins: the same operations off the event loop (blocking pool). Use these from `async def` code.
    async def aused_bytes(self) -> int:
        return await aio.run_blocking(self.used_bytes)

    async def alist(self, rel: str = "") -> list[dict]:
        return await aio.run_blocking(self.list, rel)

    async def aread_bytes(self, rel: str, limit: int = MAX_READ) -> tuple[bytes, bool]:
        return await aio.run_blocking(self.read_bytes, rel, limit)

    async def aread_text(self, rel: str, limit: int = MAX_READ) -> tuple[str, bool]:
        return await aio.run_blocking(self.read_text, rel, limit)

    async def awrite_bytes(self, rel: str, data: bytes):
        await aio.run_blocking(self.write_bytes, rel, data)

    async def awrite_text(self, rel: str, text: str):
        await aio.run_blocking(self.write_text, rel, text)

    async def amkdir(self, rel: str):
        await aio.run_blocking(self.mkdir, rel)

    async def acount(self, rel: str) -> int:
        return await aio.run_blocking(self.count, rel)

    async def adelete(self, rel: str, recursive=False):
        await aio.run_blocking(self.delete, rel, recursive)

    async def acopy_in(self, src: Path, rel: str) -> str:
        return await aio.run_blocking(self.copy_in, src, rel)

    async def acopy_out(self, rel: str, dst: Path) -> Path:
        return await aio.run_blocking(self.copy_out, rel, dst)
