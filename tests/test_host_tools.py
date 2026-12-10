"""PCH-01b: host hands run on the real PC through the executor + policy engine."""
import os

import pytest

from kai.audit import Audit
from kai.executor import Executor
from kai.grants import Grants
from kai.host.tools import Host, register_host_tools
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import ToolRegistry
from kai.vault import MemoryBackend, Vault

pytestmark = pytest.mark.skipif(os.name != "nt", reason="host hands are Windows PowerShell")


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    home = tmp_path / "home"
    home.mkdir()
    on = {"v": True}
    host = Host(home=str(home), roots=[str(home)], enabled=lambda: on["v"])
    names = register_host_tools(reg, host)
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st), Vault(MemoryBackend()))
    ex.home, ex.on, ex.names = home, on, names
    return ex


def run(ex, name, args, **ctx):
    return ex.execute(name, args, Ctx(**ctx))


def test_all_tools_registered(env):
    assert set(env.names) == {"host_query", "host_shell", "host_fs_list", "host_fs_read", "host_fs_write", "host_fs_delete"}


def test_read_query_runs_on_the_real_pc(env):
    r = run(env, "host_query", {"command": "(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory"})
    assert r.ok, r.reason
    assert "exit 0" in str(r.value) and any(ch.isdigit() for ch in str(r.value))


def test_query_refuses_writes(env):
    r = run(env, "host_query", {"command": "New-Item -ItemType Directory x"})
    assert not r.ok and "host_shell" in r.reason


def test_shell_creates_folder_in_home_without_review(env):
    target = env.home / "made"
    r = run(env, "host_shell", {"command": f"New-Item -ItemType Directory -Path '{target}' | Out-Null"})
    assert r.ok, r.reason
    assert target.is_dir()


def test_destructive_needs_review(env):
    (env.home / "old.txt").write_text("x")
    r = run(env, "host_shell", {"command": f"Remove-Item '{env.home / 'old.txt'}'"})
    assert r.status == "review"
    assert (env.home / "old.txt").exists()


def test_denied_command_never_reaches_review(env):
    r = run(env, "host_shell", {"command": "Format-Volume -DriveLetter Z"})
    assert r.status == "error" and "refused" in r.reason


def test_turned_off_is_honest(env):
    env.on["v"] = False
    r = run(env, "host_query", {"command": "Get-Date"})
    assert not r.ok and "turned off" in r.reason


def test_fs_write_read_list(env):
    p = str(env.home / "notes" / "a.txt")
    assert run(env, "host_fs_write", {"path": p, "content": "hello"}).ok
    assert "hello" in str(run(env, "host_fs_read", {"path": p}).value)
    assert "a.txt" in str(run(env, "host_fs_list", {"path": str(env.home / "notes")}).value)
    assert run(env, "host_fs_write", {"path": p, "content": "again"}).status == "review"   # overwrite asks


def test_fs_delete_is_reviewed(env):
    p = env.home / "b.txt"
    p.write_text("x")
    assert run(env, "host_fs_delete", {"path": str(p)}).status == "review"


def test_elevated_is_always_reviewed(env):
    r = run(env, "host_shell", {"command": "Get-Date", "elevated": True})
    assert r.status == "review"
