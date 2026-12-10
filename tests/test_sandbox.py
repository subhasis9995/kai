"""Sandbox conformance + escape suite (A-CP1/CP7). Real processes: AppContainer (kernel) and Restricted (Job Object)."""
import asyncio
import os
import sys
import textwrap
import time

import pytest
import pytest_asyncio

from kai.errors import SandboxUnavailable, Validation
from kai.sandbox.backends import AppContainerBackend, RestrictedBackend
from kai.sandbox.base import Sandbox, parse_command, resolve_binary
from kai.sandbox.workspace import Workspace

pytestmark = [pytest.mark.skipif(sys.platform != "win32", reason="Windows sandbox backends"),
              pytest.mark.asyncio(loop_scope="module")]


async def make(tmp_path, backend, **kw):
    ws = Workspace(tmp_path / "data" / "workspace")
    sb = Sandbox(ws, [backend], **kw)
    try:
        await sb.backend()
    except (SandboxUnavailable, OSError) as e:
        pytest.skip(f"{backend.name} unavailable here: {e}")
    return sb


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def ac_box(tmp_path_factory):
    return await make(tmp_path_factory.mktemp("ac"), AppContainerBackend())


@pytest_asyncio.fixture(scope="module", loop_scope="module", params=["appcontainer", "restricted"])
async def box(request, tmp_path_factory):
    return await make(tmp_path_factory.mktemp(request.param), AppContainerBackend() if request.param == "appcontainer" else RestrictedBackend())


async def script(sb, code, name="t.py", **kw):
    await sb.ws.awrite_text(name, textwrap.dedent(code))
    return await sb.run(f"python {name}", **kw)


# ------------------------------------------------------------------ conformance (every backend)
async def test_runs_python_and_captures_output(box):
    r = await script(box, "print('hello'); import sys; sys.stderr.write('warn')")
    assert r.ok and r.stdout.strip() == "hello" and "warn" in r.stderr and r.backend == (await box.backend()).name


async def test_exit_code_and_stderr_on_failure(box):
    r = await script(box, "raise SystemExit(3)")
    assert r.exit_code == 3 and not r.ok
    r = await script(box, "1/0")
    assert r.exit_code != 0 and "ZeroDivisionError" in r.stderr


async def test_files_written_by_code_appear_in_workspace_and_cwd_is_workspace(box):
    r = await script(box, "open('out.txt','w').write('made by code'); import os; print(os.getcwd())")
    assert r.ok and (await box.ws.aread_text("out.txt"))[0] == "made by code"
    assert os.path.normcase(r.stdout.strip()) == os.path.normcase(str(box.ws.base))


async def test_timeout_kills_and_returns_quickly(box):
    t0 = time.monotonic()
    r = await script(box, "while True: pass", timeout=2)
    assert r.timed_out and not r.ok and time.monotonic() - t0 < 10


async def test_timeout_kills_grandchildren_too(box):
    r = await script(box, """
        import subprocess, sys
        p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        print(p.pid, flush=True)
        import time; time.sleep(60)
    """, timeout=3)
    assert r.timed_out
    pid = int(r.stdout.split()[0])
    import psutil
    await asyncio.sleep(0.5)
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


async def test_output_is_capped(tmp_path):
    sb = await make(tmp_path, AppContainerBackend(), max_output=50_000)
    r = await script(sb, "import sys\nfor _ in range(200):\n    sys.stdout.write('x' * 1000 + '\\n')")
    assert r.truncated and len(r.stdout) <= 50_000


async def test_process_count_is_capped(tmp_path, box):
    sb = await make(tmp_path, AppContainerBackend(), processes=4)
    r = await script(sb, """
        import subprocess, sys
        ok = 0
        procs = []
        for i in range(30):
            try:
                procs.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3)']))
                ok += 1
            except OSError:
                break
        print(ok)
    """, timeout=15)
    assert r.timed_out or int(r.stdout.split()[0]) < 30


async def test_memory_limit_stops_allocation_bombs(tmp_path):
    sb = await make(tmp_path, AppContainerBackend(), memory_mb=128)
    r = await script(sb, "b = bytearray(1024 * 1024 * 1024); print('allocated')", timeout=20)
    assert "allocated" not in r.stdout and r.exit_code != 0


# ------------------------------------------------------------------ escape attempts (kernel isolation)
async def test_no_network_access_inside_appcontainer(ac_box):
    r = await script(ac_box, """
        import socket
        try:
            socket.create_connection(('1.1.1.1', 53), timeout=4)
            print('CONNECTED')
        except OSError as e:
            print('BLOCKED', type(e).__name__)
    """, timeout=20)
    assert "BLOCKED" in r.stdout and "CONNECTED" not in r.stdout


async def test_no_loopback_access_to_host_services(ac_box, tmp_path):
    import socket
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        r = await script(ac_box, f"""
            import socket
            try:
                socket.create_connection(('127.0.0.1', {port}), timeout=3)
                print('CONNECTED')
            except OSError as e:
                print('BLOCKED')
        """, timeout=20)
        assert "BLOCKED" in r.stdout            # local API / Ollama on this PC are out of reach too
    finally:
        srv.close()


async def test_cannot_read_files_outside_the_workspace(ac_box, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET")
    r = await script(ac_box, f"""
        try:
            print(open({str(secret)!r}).read())
        except OSError as e:
            print('DENIED', type(e).__name__)
    """)
    assert "DENIED" in r.stdout and "TOP-SECRET" not in r.stdout + r.stderr


async def test_cannot_read_the_users_home_or_env_file(ac_box):
    home = os.path.expanduser("~")
    r = await script(ac_box, f"""
        import os
        try:
            print(len(os.listdir({home!r})))
        except OSError:
            print('DENIED')
    """)
    assert "DENIED" in r.stdout


async def test_cannot_write_outside_the_workspace(ac_box, tmp_path):
    target = tmp_path / "planted.txt"
    r = await script(ac_box, f"""
        try:
            open({str(target)!r}, 'w').write('x'); print('WROTE')
        except OSError:
            print('DENIED')
    """)
    assert "DENIED" in r.stdout and not target.exists()


async def test_parent_environment_does_not_leak(ac_box, monkeypatch):
    monkeypatch.setenv("KAI_TEST_SECRET", "s3cr3t-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    r = await script(ac_box, "import os; print(sorted(k for k in os.environ if 'KEY' in k or 'SECRET' in k or 'TOKEN' in k))")
    assert r.stdout.strip() == "[]" and "s3cr3t" not in r.stdout


async def test_junction_to_outside_is_useless_from_inside(ac_box, tmp_path):
    from kai import aio
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "s.txt").write_text("nope")
    link = ac_box.ws.base / "j"
    if (await aio.run_process(["cmd", "/c", "mklink", "/J", str(link), str(outside)], timeout=20)).returncode != 0:
        pytest.skip("cannot create a junction here")
    r = await script(ac_box, "\ntry:\n    print(open('j/s.txt').read())\nexcept OSError:\n    print('DENIED')\n")
    assert "DENIED" in r.stdout and "nope" not in r.stdout


async def test_workspace_packages_dir_is_importable(ac_box):
    await ac_box.ws.awrite_text(".pkgs/mypkg.py", "VALUE = 42")
    r = await script(ac_box, "import sys; sys.path.insert(0, '.pkgs'); import mypkg; print(mypkg.VALUE)")
    assert r.ok and r.stdout.strip() == "42"


# ------------------------------------------------------------------ command validation (facade)
@pytest.mark.parametrize("cmd", ["powershell -c dir", "cmd /c dir", "curl http://x", "rm -rf /", "bash -c ls", "C:\\Windows\\notepad.exe"])
async def test_only_allowlisted_programs(cmd):
    with pytest.raises(Validation):
        resolve_binary(parse_command(cmd)[0])


@pytest.mark.parametrize("cmd", ["", "   ", "|| python", "$(x) a.py"])
async def test_empty_or_shell_first_token_rejected(cmd):
    with pytest.raises(Validation):
        parse_command(cmd)


async def test_status_reports_backend_and_usage(ac_box):
    st = await ac_box.status()
    assert st["active"] == "appcontainer" and st["backends"][0]["isolation"] == "kernel" and st["backends"][0]["network"] is False
    assert st["quota_bytes"] > 0


async def test_audit_records_runs_without_code_or_output(tmp_path):
    from kai.audit import Audit
    from kai.store import Store
    audit = Audit(Store(tmp_path / "d.db"))
    sb = await make(tmp_path, AppContainerBackend(), audit=audit)
    await script(sb, "print('SECRET-OUTPUT-XYZ')")
    rows = audit.query(action="sandbox.run")
    assert rows and rows[0]["outcome"] == "ok" and "SECRET-OUTPUT-XYZ" not in str(rows)


# ------------------------------------------------------------------ cancellation: nothing outlives the call
async def _wait_for_pid(chunks, tries=100):
    for _ in range(tries):
        if chunks:
            return int(chunks[0].split()[0])
        await asyncio.sleep(0.1)
    raise AssertionError("child never printed its pid")


async def test_cancelling_a_run_kills_the_child_and_its_children(box):
    await box.ws.awrite_text("c.py", textwrap.dedent("""
        import os, subprocess, sys, time
        p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        print(os.getpid(), p.pid, flush=True)
        time.sleep(60)
    """))
    seen = []
    task = asyncio.ensure_future(box.run("python c.py", timeout=60, on_output=lambda stream, chunk: stream == "stdout" and seen.append(chunk.decode())))
    pid = await _wait_for_pid(seen)
    grand = int(seen[0].split()[1])
    t0 = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - t0 < 10
    import psutil
    await asyncio.sleep(0.3)
    for p in (pid, grand):
        assert not psutil.pid_exists(p) or psutil.Process(p).status() == psutil.STATUS_ZOMBIE


async def test_asyncio_timeout_around_a_run_also_kills_it(ac_box):
    await ac_box.ws.awrite_text("w.py", "import os, time; print(os.getpid(), flush=True); time.sleep(60)")
    seen = []
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(3):
            await ac_box.run("python w.py", timeout=60, on_output=lambda stream, chunk: stream == "stdout" and seen.append(chunk.decode()))
    pid = int(seen[0].split()[0])
    import psutil
    await asyncio.sleep(0.3)
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


async def test_run_does_not_block_the_event_loop(box):
    """A 2 s busy child must not stall other coroutines (ticks keep flowing while it runs)."""
    ticks = []

    async def ticker():
        while True:
            ticks.append(time.monotonic())
            await asyncio.sleep(0.05)
    t = asyncio.ensure_future(ticker())
    try:
        r = await script(box, "import time; time.sleep(1.5)", timeout=20)
    finally:
        t.cancel()
    assert r.ok and len(ticks) > 15 and max(b - a for a, b in zip(ticks, ticks[1:], strict=False)) < 0.5


async def test_sandbox_isolated_method(tmp_path):
    ws = Workspace(tmp_path / "ws")
    sb = Sandbox(ws, [])
    assert sb.isolated() is False

    class FakeBackend:
        def __init__(self, isolation, network):
            self.isolation = isolation
            self.network = network

    sb._active = FakeBackend("kernel", False)
    assert sb.isolated() is True
    sb._active = FakeBackend("process", True)
    assert sb.isolated() is False
    sb._active = FakeBackend("kernel", True)
    assert sb.isolated() is False


async def test_computer_tools_dynamic_unisolated_tags():
    from kai.sandbox.tools import register_computer_tools
    from kai.tools_registry import ToolRegistry

    class FakeComputer:
        def __init__(self, is_iso=False):
            self._iso = is_iso
            self.ws = None

        def isolated(self):
            return self._iso

        async def status(self):
            return {"active": "restricted", "used_bytes": 0, "quota_bytes": 100, "jobs": []}

    fc = FakeComputer(is_iso=False)
    reg = ToolRegistry()
    register_computer_tools(reg, fc)
    t_run = reg.get("computer_run")
    t_job = reg.get("computer_job_start")
    eff_run = t_run.effective({"command": "echo 1"})
    assert "unisolated" in eff_run.tags
    assert "network" in eff_run.tags

    eff_job = t_job.effective({"command": "echo 1"})
    assert "unisolated" in eff_job.tags
    assert "network" in eff_job.tags

    # flip isolated to True
    fc._iso = True
    eff_run2 = t_run.effective({"command": "echo 1"})
    assert "unisolated" not in eff_run2.tags
    assert "network" not in eff_run2.tags

    # status formatting check
    st_tool = reg.get("computer_status")
    res = await st_tool.handler()
    assert "NOT isolated: runs with your account and network" in res

