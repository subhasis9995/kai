"""Host hands (PCH-01b, ADR-021): chat can use the user's real PC - hardware, files, folders, apps, network, cleanup.

Everything goes through the ToolRegistry and the policy engine (ADR-006). Risk is decided per call by `classify`:
  host_query     READ only: refuses any command that is not read-only (safe for plans and decompose steps)
  host_shell     any PowerShell; READ / WRITE_LOCAL run on the normal autonomy setting, DESTRUCTIVE is always a review card,
                 denied commands are refused before any review. `elevated=True` runs through a UAC prompt, always reviewed.
  host_fs_list / host_fs_read / host_fs_write / host_fs_delete   structured file access; delete goes to the Recycle Bin.
Output is untrusted (a file's content can never steer the run). The script goes to PowerShell in a temp file, never argv
(Windows 32k argv limit, PH). Off switch: setting `computer.host_access` (default on)."""
from __future__ import annotations

import ntpath
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from .. import aio
from ..errors import PolicyDenied, Timeout, Validation
from ..tools_registry import Risk, Tool, ToolRegistry, Untrusted
from .classify import Verdict, classify, expand_path, protected

SETTING = "computer.host_access"
ROOTS_SETTING = "computer.host_roots"
OUT_CAP = 8000
ADMIN_RE = re.compile(r"access (?:is )?denied|requires elevation|run as administrator|administrator privileges|"
                      r"permissiondenied|unauthorizedaccess|not have permission", re.I)
PRELUDE = ("$ProgressPreference = 'SilentlyContinue'\n"
           "try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}\n"
           "$OutputEncoding = [Text.Encoding]::UTF8\n")


def powershell() -> str | None:
    return shutil.which("powershell") or shutil.which("pwsh")


def _cap(text: str, n: int = OUT_CAP) -> str:
    text = text or ""
    if len(text) <= n:
        return text
    half = n // 2
    return f"{text[:half]}\n…[{len(text) - n} characters cut]…\n{text[-half:]}"


class Host:
    """The real PC: home folder, the folders writes may land in, and a PowerShell runner."""

    def __init__(self, *, home: str | None = None, roots: list[str] | None = None, enabled: Callable[[], bool] | None = None,
                 exe: str | None = None):
        self.home = home or str(Path.home())
        temp = tempfile.gettempdir()
        self._roots = roots
        self._default_roots = [self.home, temp]
        self.enabled = enabled or (lambda: True)
        self.exe = exe or powershell()

    def roots(self) -> list[str]:
        return list(self._roots or self._default_roots)

    def add_root(self, path: str) -> None:
        self._default_roots.append(str(path))

    def verdict(self, command: str, cwd: str = "") -> Verdict:
        return classify(command, home=self.home, roots=self.roots(), cwd=cwd or self.home)

    def check(self, command: str, cwd: str = "") -> Verdict:
        if not self.enabled():
            raise PolicyDenied("using this computer is turned off (Settings: computer.host_access)")
        v = self.verdict(command, cwd)
        if v.denied:
            raise PolicyDenied(f"refused: {v.denied}. This is never run automatically; do it yourself if you really mean it.")
        return v

    async def run(self, command: str, cwd: str = "", timeout: float = 120, elevated: bool = False) -> dict:  # noqa: ASYNC109 - the child is killed on deadline
        if not self.exe:
            raise Validation("PowerShell is not available on this computer")
        cwd = cwd or self.home
        if not await aio.run_blocking(os.path.isdir, cwd):
            raise Validation(f"folder does not exist: {cwd}")
        tmp = Path(tempfile.gettempdir()) / "kai-host"
        tmp.mkdir(parents=True, exist_ok=True)
        tag = uuid.uuid4().hex[:10]
        script = tmp / f"cmd-{tag}.ps1"
        body = PRELUDE + command + "\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\n"
        try:
            if elevated:
                return await self._run_elevated(body, cwd, timeout, tmp, tag)
            script.write_text(body, encoding="utf-8-sig")
            args = [self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)]
            try:
                r = await aio.run_process(args, timeout=timeout, cwd=cwd)
            except Timeout:
                return {"exit_code": -1, "stdout": "", "stderr": f"timed out after {timeout:.0f}s", "timed_out": True,
                        "needs_admin": False}
            return {"exit_code": r.returncode, "stdout": r.stdout, "stderr": r.stderr, "timed_out": False,
                    "needs_admin": r.returncode != 0 and bool(ADMIN_RE.search(r.stderr + r.stdout))}
        finally:
            for p in tmp.glob(f"*-{tag}.*"):
                try:
                    p.unlink()
                except OSError:
                    pass

    async def _run_elevated(self, body: str, cwd: str, timeout: float, tmp: Path, tag: str) -> dict:  # noqa: ASYNC109
        """One UAC prompt; the elevated child writes its output to a file we read back."""
        out = tmp / f"out-{tag}.txt"
        inner = tmp / f"inner-{tag}.ps1"
        inner.write_text(f"Set-Location -LiteralPath '{cwd}'\n& {{\n{body}\n}} *> '{out}'\nexit $LASTEXITCODE\n", encoding="utf-8-sig")
        outer = tmp / f"outer-{tag}.ps1"
        outer.write_text(
            f"$p = Start-Process -FilePath '{self.exe}' -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
            f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','\"{inner}\"'\nexit $p.ExitCode\n", encoding="utf-8-sig")
        try:
            r = await aio.run_process([self.exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(outer)],
                                      timeout=timeout + 60, cwd=cwd)
        except Timeout:
            return {"exit_code": -1, "stdout": "", "stderr": "timed out (was the administrator prompt answered?)",
                    "timed_out": True, "needs_admin": False}
        text = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
        declined = r.returncode != 0 and not out.exists()
        return {"exit_code": r.returncode, "stdout": text, "stderr": "administrator prompt was declined" if declined else r.stderr,
                "timed_out": False, "needs_admin": False}


def fmt(r: dict, elevated: bool = False) -> str:
    head = f"exit {r['exit_code']}" + (" (timed out)" if r["timed_out"] else "") + (" [as administrator]" if elevated else "")
    parts = [head, _cap(r["stdout"].rstrip())]
    if r["stderr"].strip():
        parts.append("stderr: " + _cap(r["stderr"].rstrip(), 3000))
    if r.get("needs_admin"):
        parts.append("This needs administrator rights. Ask the user, then call host_shell again with elevated=true "
                     "(they will see a review card and a Windows administrator prompt).")
    return "\n".join(p for p in parts if p)


# --------------------------------------------------------------------------- recycle bin
def recycle(path: str) -> None:
    """Move a file or folder to the Recycle Bin (SHFileOperationW + FOF_ALLOWUNDO), so a deletion can be undone by hand."""
    import ctypes  # noqa: PLC0415 - Windows only
    from ctypes import wintypes  # noqa: PLC0415

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    fo_delete, allow_undo, no_confirm, silent, no_error_ui = 3, 0x40, 0x10, 0x4, 0x400
    op = SHFILEOPSTRUCTW(None, fo_delete, os.path.abspath(path) + "\0", None,
                         allow_undo | no_confirm | silent | no_error_ui, False, None, None)
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0 or op.fAnyOperationsAborted:
        raise OSError(f"could not move {path} to the Recycle Bin (code {rc})")


# --------------------------------------------------------------------------- args
class Cmd(BaseModel):
    command: str = Field(min_length=1, max_length=20000, description="PowerShell command or short script")
    cwd: str = ""
    timeout: float = Field(120, ge=1, le=900)


class ShellCmd(Cmd):
    elevated: bool = False


class FsPath(BaseModel):
    path: str = Field(min_length=1)


class FsRead(FsPath):
    max_chars: int = Field(20000, ge=100, le=200000)


class FsWrite(FsPath):
    content: str = Field(max_length=2_000_000)
    append: bool = False


def register_host_tools(reg: ToolRegistry, host: Host, *, probe: Callable[[], bool] | None = None) -> list[str]:
    def shell_risk(a: dict) -> Risk:
        v = host.verdict(a.get("command", ""), a.get("cwd", ""))
        if v.denied:
            return Risk.READ   # refused in prepare_fn before any review card
        return Risk.DESTRUCTIVE if a.get("elevated") else v.risk

    def shell_preview(a: dict) -> str:
        v = host.verdict(a.get("command", ""), a.get("cwd", ""))
        why = "; ".join(dict.fromkeys(v.reasons))[:200]
        admin = " as administrator" if a.get("elevated") else ""
        return f"Run on this PC{admin}: {str(a.get('command', ''))[:300]}" + (f"  ({why})" if why else "")

    def shell_prepare(a: dict) -> dict:
        host.check(a.get("command", ""), a.get("cwd", ""))
        return a

    def query_prepare(a: dict) -> dict:
        v = host.check(a.get("command", ""), a.get("cwd", ""))
        if v.risk != Risk.READ:
            raise PolicyDenied("host_query only runs read-only commands; use host_shell for this ("
                               + "; ".join(v.reasons[-2:]) + ")")
        return a

    async def query(command, cwd="", timeout=120):  # noqa: ASYNC109
        return Untrusted("host", fmt(await host.run(command, cwd, timeout)))

    async def shell(command, cwd="", timeout=120, elevated=False):  # noqa: ASYNC109
        return Untrusted("host", fmt(await host.run(command, cwd, timeout, elevated), elevated))

    def _path(a: dict) -> str:
        p = expand_path(a.get("path", ""), host.home, host.home)
        if p is None:
            raise Validation(f"cannot resolve path: {a.get('path')}")
        return p

    def fs_prepare(a: dict) -> dict:
        if not host.enabled():
            raise PolicyDenied("using this computer is turned off (Settings: computer.host_access)")
        p = _path(a)
        return {**a, "path": p}

    def delete_prepare(a: dict) -> dict:
        a = fs_prepare(a)
        if protected(a["path"], host.home):
            raise PolicyDenied(f"refused: {a['path']} is a drive, system or profile root")
        return a

    def write_risk(a: dict) -> Risk:
        try:
            p = _path(a)
        except Validation:
            return Risk.DESTRUCTIVE
        inside = any(ntpath.normcase(p).startswith(ntpath.normcase(ntpath.normpath(r)).rstrip("\\") + "\\") for r in host.roots())
        if not inside or (os.path.exists(p) and not a.get("append")):
            return Risk.DESTRUCTIVE   # outside the allowed folders, or overwriting a file
        return Risk.WRITE_LOCAL

    async def fs_list(path):
        def _ls():
            rows = []
            with os.scandir(path) as it:
                for e in sorted(it, key=lambda e: (not e.is_dir(), e.name.lower()))[:500]:
                    try:
                        size = "" if e.is_dir() else f"  {e.stat().st_size}b"
                    except OSError:
                        size = ""
                    rows.append(("[dir] " if e.is_dir() else "") + e.name + size)
            return "\n".join(rows) or "(empty)"
        return Untrusted("host", await aio.run_blocking(_ls))

    async def fs_read(path, max_chars=20000):
        def _rd():
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read(max_chars + 1)
        text = await aio.run_blocking(_rd)
        return Untrusted("host", text[:max_chars] + ("\n…[truncated]" if len(text) > max_chars else ""))

    async def fs_write(path, content, append=False):
        def _wr():
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            with open(path, "a" if append else "w", encoding="utf-8") as f:
                f.write(content)
        await aio.run_blocking(_wr)
        return f"{'appended' if append else 'wrote'} {len(content)} characters to {path}"

    async def fs_delete(path):
        if not await aio.run_blocking(os.path.exists, path):
            raise Validation(f"not found: {path}")
        await aio.run_blocking(recycle, path)
        return f"moved {path} to the Recycle Bin (restore it from there if needed)"

    T = Tool
    tools = [
        T("host_query", "Look at the user's real PC (read-only PowerShell): hardware, RAM, GPU, CPU, disks, OS, processes, "
          "installed apps, network, files and folder sizes.", Cmd, Risk.READ, query, untrusted_output=True,
          prepare_fn=query_prepare, timeout_s=0),
        T("host_shell", "Do things on the user's real PC with PowerShell: create files or folders, clean temp files, empty the "
          "recycle bin, flush DNS, start apps, change settings. Risky commands are shown to the user for approval first.",
          ShellCmd, Risk.WRITE_LOCAL, shell, untrusted_output=True, risk_fn=shell_risk, preview_fn=shell_preview,
          prepare_fn=shell_prepare, tags=("unisolated", "network"), timeout_s=0),
        T("host_fs_list", "List a folder on the user's real PC (~ = home, e.g. ~\\Desktop).", FsPath, Risk.READ, fs_list,
          untrusted_output=True, prepare_fn=fs_prepare),
        T("host_fs_read", "Read a text file on the user's real PC.", FsRead, Risk.READ, fs_read, untrusted_output=True,
          prepare_fn=fs_prepare),
        T("host_fs_write", "Create or append to a text file on the user's real PC (overwriting asks first).", FsWrite,
          Risk.WRITE_LOCAL, fs_write, risk_fn=write_risk, prepare_fn=fs_prepare,
          preview_fn=lambda a: f"Write {len(a.get('content', ''))} characters to {a.get('path')}"),
        T("host_fs_delete", "Move a file or folder on the user's real PC to the Recycle Bin (always asks first).", FsPath,
          Risk.DESTRUCTIVE, fs_delete, prepare_fn=delete_prepare, preview_fn=lambda a: f"Move to Recycle Bin: {a.get('path')}"),
    ]
    why = "no PowerShell, or not Windows, or turned off"
    return [t.name for t in tools if reg.register(t, replace=True, probe=probe, degraded_reason=why) is not None]


def available(st=None) -> bool:
    """Probe (ADR-008 D5): a real Windows PowerShell, and the user has not turned host access off."""
    on = True if st is None else bool(st.get_setting(SETTING, True))
    return on and os.name == "nt" and powershell() is not None


def build_host(svc) -> Host:
    st = svc.st
    roots = st.get_setting(ROOTS_SETTING, None)
    host = Host(roots=list(roots) if roots else None, enabled=lambda: bool(st.get_setting(SETTING, True)))
    comp = getattr(svc, "computer", None)
    if comp is not None and not roots:
        host.add_root(str(comp.ws.root))
    register_host_tools(svc.hands.registry, host, probe=lambda: available(st))
    return host

