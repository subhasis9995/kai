"""Windows process isolation primitives (ctypes): Job Object limits, AppContainer profile + spawn, pipe capture.

AppContainer = the same kernel sandbox Edge and Store apps use: no network capability, file access only where the
container SID has been granted an ACL. A Job Object adds CPU/memory/process-count/time limits and kills everything
when closed. No admin rights and no installation are needed.

Threading model: `run_process` is a pure blocking helper (ctypes: CreateProcess, Job Object, pipe reader threads). It is
only ever called through `arun_process`, which runs it via `aio.run_blocking` and turns task cancellation into a Job
Object kill (the child tree is gone before the CancelledError propagates)."""
import asyncio
import ctypes
import logging
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass

from .. import aio
from ..errors import Timeout

log = logging.getLogger("kai.sandbox.win")
IS_WIN = sys.platform == "win32"

if IS_WIN:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    userenv = ctypes.WinDLL("userenv", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    ole = ctypes.WinDLL("ole32")

    PSID = ctypes.c_void_p
    HRESULT = ctypes.c_long

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", wintypes.LPVOID), ("bInheritHandle", wintypes.BOOL)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                    ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                    ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                    ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                    ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE), ("dwProcessId", wintypes.DWORD),
                    ("dwThreadId", wintypes.DWORD)]

    class SECURITY_CAPABILITIES(ctypes.Structure):
        _fields_ = [("AppContainerSid", PSID), ("Capabilities", ctypes.c_void_p), ("CapabilityCount", wintypes.DWORD),
                    ("Reserved", wintypes.DWORD)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class JOBOBJECT_BASIC_UI_RESTRICTIONS(ctypes.Structure):
        _fields_ = [("UIRestrictionsClass", wintypes.DWORD)]

    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.CreatePipe.argtypes = [ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE), ctypes.c_void_p, wintypes.DWORD]
    k32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
    k32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.ResumeThread.argtypes = [wintypes.HANDLE]
    k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                                              ctypes.c_void_p, ctypes.c_void_p]
    k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    k32.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
                                   wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    userenv.CreateAppContainerProfile.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                                  wintypes.DWORD, ctypes.POINTER(PSID)]
    userenv.CreateAppContainerProfile.restype = HRESULT
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(PSID)]
    userenv.DeriveAppContainerSidFromAppContainerName.restype = HRESULT
    advapi.ConvertSidToStringSidW.argtypes = [PSID, ctypes.POINTER(wintypes.LPWSTR)]
    k32.LocalFree.argtypes = [ctypes.c_void_p]
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]

EXTENDED_STARTUPINFO_PRESENT, CREATE_SUSPENDED, CREATE_NO_WINDOW, CREATE_UNICODE_ENVIRONMENT = 0x80000, 0x4, 0x8000000, 0x400
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020009, 0x00020002
STARTF_USESTDHANDLES, HANDLE_FLAG_INHERIT = 0x100, 1
LIMIT_ACTIVE_PROCESS, LIMIT_PROCESS_MEMORY, LIMIT_JOB_MEMORY, LIMIT_KILL_ON_CLOSE, LIMIT_DIE_ON_UNHANDLED = 0x8, 0x100, 0x200, 0x2000, 0x400
ERROR_ALREADY_EXISTS_HR = -2147024713  # 0x800700B7
WAIT_TIMEOUT = 0x102


class SandboxError(OSError):
    pass


def _winerr(what):
    return SandboxError(f"{what} failed (Windows error {ctypes.get_last_error()})")


@dataclass
class Limits:
    memory_mb: int = 512
    processes: int = 16
    timeout: float = 60.0
    max_output: int = 1_000_000


def make_job(limits: Limits):
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise _winerr("CreateJobObject")
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = LIMIT_ACTIVE_PROCESS | LIMIT_PROCESS_MEMORY | LIMIT_KILL_ON_CLOSE | LIMIT_DIE_ON_UNHANDLED
    info.BasicLimitInformation.ActiveProcessLimit = limits.processes
    info.ProcessMemoryLimit = limits.memory_mb * 1024 * 1024
    if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        raise _winerr("SetInformationJobObject(limits)")
    ui = JOBOBJECT_BASIC_UI_RESTRICTIONS(0xFF)
    k32.SetInformationJobObject(job, 4, ctypes.byref(ui), ctypes.sizeof(ui))  # best effort: no clipboard/desktop/etc.
    return job


def app_container_sid(name: str = "kai.sandbox") -> tuple[int, str]:
    """Create (or reuse) the AppContainer profile. Returns (PSID pointer, string SID for ACL grants)."""
    sid = PSID()
    hr = userenv.CreateAppContainerProfile(name, "Kai agent sandbox", "Isolated agent workspace", None, 0, ctypes.byref(sid))
    if hr == ERROR_ALREADY_EXISTS_HR:
        hr = userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid))
    if hr != 0:
        raise SandboxError(f"AppContainer profile unavailable (HRESULT {hr & 0xFFFFFFFF:#x})")
    s = wintypes.LPWSTR()
    if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(s)):
        raise _winerr("ConvertSidToStringSid")
    text = s.value
    k32.LocalFree(s)
    return sid.value, text


async def _icacls(cmd: list[str], timeout: float = 120.0) -> tuple[int, str]:  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
    """Run icacls without a console window; kill and reap it on timeout or cancellation."""
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                stdin=asyncio.subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except BaseException:   # timeout or cancellation: never leave the child behind
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()
        raise
    return proc.returncode, out.decode("utf-8", "replace")


async def grant(sid_text: str, path, rights: str = "M", recursive: bool = True):
    """icacls grant on a folder: inherited by new children, and (recursive) applied to existing ones too.
    rights: RX read+execute, M modify."""
    cmd = ["icacls", str(path), "/grant", f"*{sid_text}:(OI)(CI)({rights})", "/Q"] + (["/T"] if recursive else [])
    code, out = await _icacls(cmd)
    if code != 0:
        raise SandboxError(f"could not grant access to {path}: {out.strip()[:120]}")


async def revoke(sid_text: str, path):
    await _icacls(["icacls", str(path), "/remove", f"*{sid_text}"])


async def run_hidden(argv: list[str], timeout: float = 240.0) -> aio.ProcResult:  # noqa: ASYNC109 - per-call deadline enforced by the process supervisor (kills the tree), not asyncio.timeout
    """`aio.run_process` for host tools on Windows with no console window (pip, uv)."""
    proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                                                stdin=asyncio.subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError as e:
        await _kill(proc)
        raise Timeout(f"{os.path.basename(argv[0])} timed out after {timeout}s", cause=e) from e
    except BaseException:
        await _kill(proc)
        raise
    return aio.ProcResult(proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))


async def _kill(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    await proc.wait()


def _env_block(env: dict) -> ctypes.Array:
    text = "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
    return (ctypes.c_wchar * len(text))(*text)   # NOT create_unicode_buffer: it stops at the first NUL


def _pipe():
    r, w = wintypes.HANDLE(), wintypes.HANDLE()
    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    if not k32.CreatePipe(ctypes.byref(r), ctypes.byref(w), ctypes.byref(sa), 0):
        raise _winerr("CreatePipe")
    k32.SetHandleInformation(r, HANDLE_FLAG_INHERIT, 0)  # parent's read end must not be inherited
    return r, w


def _pipe_in():
    """Pipe for the child's stdin: the child gets the read end, the parent keeps the (non-inherited) write end."""
    r, w = wintypes.HANDLE(), wintypes.HANDLE()
    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    if not k32.CreatePipe(ctypes.byref(r), ctypes.byref(w), ctypes.byref(sa), 0):
        raise _winerr("CreatePipe(stdin)")
    k32.SetHandleInformation(w, HANDLE_FLAG_INHERIT, 0)
    return r, w


def _stdin_writer(handle, q, ):
    n = wintypes.DWORD()
    try:
        while True:
            data = q.get()
            if data is None:
                return
            buf = ctypes.create_string_buffer(data, len(data))
            if not k32.WriteFile(handle, buf, len(data), ctypes.byref(n), None):
                return   # the child closed its stdin
    finally:
        k32.CloseHandle(handle)


def _reader(handle, cap, out: list, state: dict, on_chunk=None):
    buf = ctypes.create_string_buffer(65536)
    n = wintypes.DWORD()
    total = 0
    while k32.ReadFile(handle, buf, 65536, ctypes.byref(n), None) and n.value:
        chunk = buf.raw[: n.value]
        if on_chunk:
            try:
                on_chunk(chunk)
            except Exception:  # noqa: BLE001 - a broken observer must not stall the child's pipe
                log.debug("output observer failed", exc_info=True)
        if total < cap:
            out.append(chunk[: cap - total])
        total += n.value
    state["total"] = total


@dataclass
class Spawned:
    exit_code: int
    stdout: bytes
    stderr: bytes
    timed_out: bool
    truncated: bool
    duration_ms: int


def run_process(argv: list[str], cwd: str, env: dict, limits: Limits, app_sid: int | None = None, on_output=None,
                cancel: threading.Event | None = None, stdin_q=None) -> Spawned:
    """Run argv with limits; inside an AppContainer when `app_sid` is given. Kills the whole tree on timeout."""
    if not IS_WIN:
        raise SandboxError("Windows only")
    cmdline = subprocess.list2cmdline(argv)
    job = make_job(limits)
    out_r, out_w = _pipe()
    err_r, err_w = _pipe()
    if stdin_q is not None:
        nul, in_w = _pipe_in()               # interactive: the child reads what the human types
        nul = nul.value
    else:
        nul, in_w = k32.CreateFileW("NUL", 0x80000000, 3, None, 3, 0, None), None   # stdin: NUL
    pi = PROCESS_INFORMATION()
    si = STARTUPINFOEXW()
    si.StartupInfo.cb = ctypes.sizeof(si)
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
    si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = nul, out_w, err_w
    handles = (wintypes.HANDLE * 3)(nul, out_w, err_w)
    for h in (nul,):
        k32.SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
    count = 2 if app_sid else 1
    size = ctypes.c_size_t()
    k32.InitializeProcThreadAttributeList(None, count, 0, ctypes.byref(size))
    attr = ctypes.create_string_buffer(size.value)
    if not k32.InitializeProcThreadAttributeList(attr, count, 0, ctypes.byref(size)):
        raise _winerr("InitializeProcThreadAttributeList")
    sc = SECURITY_CAPABILITIES()
    if app_sid:
        sc.AppContainerSid = app_sid
        if not k32.UpdateProcThreadAttribute(attr, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, ctypes.byref(sc),
                                             ctypes.sizeof(sc), None, None):
            raise _winerr("UpdateProcThreadAttribute(security)")
    if not k32.UpdateProcThreadAttribute(attr, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, ctypes.sizeof(handles), None, None):
        raise _winerr("UpdateProcThreadAttribute(handles)")
    si.lpAttributeList = ctypes.cast(attr, ctypes.c_void_p)
    cmd = ctypes.create_unicode_buffer(cmdline, len(cmdline) + 1)
    t0 = time.monotonic()
    open_handles = {out_w.value, err_w.value, nul}   # closed exactly once, whatever path we take

    def close_child_ends():
        for h in list(open_handles):  # noqa: PERF101 - copy needed: discard() below mutates the set during iteration
            k32.CloseHandle(h)
            open_handles.discard(h)
    try:
        ok = k32.CreateProcessW(None, cmd, None, None, True,
                                EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                                _env_block(env), cwd, ctypes.byref(si), ctypes.byref(pi))
        if not ok:
            raise _winerr(f"CreateProcess({os.path.basename(argv[0])})")
        close_child_ends()
        if not k32.AssignProcessToJobObject(job, pi.hProcess):
            k32.TerminateProcess(pi.hProcess, 1)
            raise _winerr("AssignProcessToJobObject")
        o, e, so, se = [], [], {}, {}
        ts = [threading.Thread(target=_reader, args=(out_r, limits.max_output, o, so,  # noqa: TID251 - ctypes ReadFile/WriteFile on anonymous pipes cannot be awaited; runs inside the blocking pool
                                                     (lambda c: on_output("stdout", c)) if on_output else None), daemon=True),
              threading.Thread(target=_reader, args=(err_r, limits.max_output, e, se,  # noqa: TID251 - ctypes ReadFile/WriteFile on anonymous pipes cannot be awaited; runs inside the blocking pool
                                                     (lambda c: on_output("stderr", c)) if on_output else None), daemon=True)]
        [t.start() for t in ts]
        if stdin_q is not None:
            threading.Thread(target=_stdin_writer, args=(in_w, stdin_q), daemon=True).start()  # noqa: TID251 - ctypes ReadFile/WriteFile on anonymous pipes cannot be awaited; runs inside the blocking pool
        k32.ResumeThread(pi.hThread)
        deadline = time.monotonic() + limits.timeout
        timed_out = False
        while True:                                   # short slices so a Stop request is honoured quickly
            if k32.WaitForSingleObject(pi.hProcess, 100) != WAIT_TIMEOUT:
                break
            if cancel is not None and cancel.is_set():
                k32.TerminateJobObject(job, 130)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
        if timed_out:
            k32.TerminateJobObject(job, 1)
            k32.WaitForSingleObject(pi.hProcess, 3000)
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        k32.TerminateJobObject(job, 0)          # nothing may outlive the command (background children included)
        if stdin_q is not None:
            stdin_q.put(None)
        [t.join(3) for t in ts]
        trunc = so.get("total", 0) > limits.max_output or se.get("total", 0) > limits.max_output
        return Spawned(int(code.value) if not timed_out else 124, b"".join(o), b"".join(e), timed_out, trunc,
                       int((time.monotonic() - t0) * 1000))
    finally:
        close_child_ends()
        k32.DeleteProcThreadAttributeList(attr)
        for h in (pi.hThread, pi.hProcess, out_r, err_r, job):
            if h:
                k32.CloseHandle(h)



class _AnyFlag:
    """Event-like: set when the caller's cancel Event or our own stop flag is set."""

    def __init__(self, *flags):
        self._flags = [f for f in flags if f is not None]

    def is_set(self) -> bool:
        return any(f.is_set() for f in self._flags)


async def arun_process(argv: list[str], cwd: str, env: dict, limits: Limits, app_sid: int | None = None, on_output=None,
                       cancel: threading.Event | None = None, stdin_q=None) -> Spawned:
    """Async `run_process`. The command is supervised on the blocking pool (ctypes has no awaitable process API);
    on timeout the Job Object kills the whole tree (exit code 124). If the awaiting task is cancelled the supervisor is
    told to stop, the tree is terminated within ~100 ms and we wait for it before re-raising: no child outlives the
    call."""
    stop = threading.Event()
    fut = asyncio.ensure_future(aio.run_blocking(run_process, argv, cwd, env, limits, app_sid, on_output,
                                                 _AnyFlag(cancel, stop), stdin_q))
    try:
        return await asyncio.shield(fut)
    except asyncio.CancelledError:
        stop.set()
        await asyncio.wait({fut}, timeout=15)
        raise
