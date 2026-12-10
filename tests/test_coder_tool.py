"""PC-28/C-H5+C-H6: `code_task` registered as a policed `Risk.WRITE_LOCAL` tool, with a post-run deletion
guard that escalates instead of silently committing a coder run that removed pre-existing files."""
import inspect

import pytest
from tests.test_coder import result_line

from kai import aio
from kai.audit import Audit
from kai.coder import Coder, NeedsApproval, register_coder_tools
from kai.config import Config
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry
from kai.workspace import ensure_workspace, finish_task


class FakeStream:
    """Same shape as `tests/test_coder.py`'s fake transport; a per-instance `side_effect(cwd)` lets a scenario
    mutate the workspace (e.g. delete a file) the way a real coder run editing files on disk would."""

    def __init__(self, lines=(), rc=0, side_effect=None):
        self.calls, self.lines, self.rc, self.side_effect = [], list(lines), rc, side_effect

    async def __call__(self, cmd, *, idle_timeout, on_line, env=None, cwd=None, input=None, **kw):
        self.calls.append((cmd, cwd))
        if self.side_effect is not None:
            self.side_effect(cwd)
        for line in self.lines:
            r = on_line(line)
            if inspect.isawaitable(r):
                await r
        return aio.ProcResult(self.rc, "".join(self.lines), "")


def build(tmp_path, run_cmd):
    """Full real Executor stack (registry + policy + reviews + receipts + audit + grants + killswitch) over one
    Store, mirroring `tests/test_executor.py`/`test_cognition.py`'s own fixture style, so this test proves the
    tool actually goes through policy/receipts/audit - not just that its handler runs."""
    st = Store(tmp_path / "k.db")
    audit = Audit(st)
    reg = ToolRegistry()
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    coder = Coder(Config(), st, run=run_cmd, git=lambda *a, **k: None)
    names = register_coder_tools(reg, coder, st, Config())
    return st, reg, ex, names


@pytest.fixture
def workspace_task(tmp_path):
    ws_root = tmp_path / "ws"
    ensure_workspace(ws_root)
    st = Store(tmp_path / "k.db")
    tid = st.create_task("cli", "me", "build stuff", workspace=ws_root)
    return st, tid, ws_root


def test_probe_reports_unavailable_when_backend_binary_missing(tmp_path, monkeypatch):
    monkeypatch.setattr("kai.coder.shutil.which", lambda name: None)
    st = Store(tmp_path / "k.db")
    reg = ToolRegistry()
    cfg = Config()
    coder = Coder(cfg, st, run=FakeStream([result_line()]), git=lambda *a, **k: None)
    names = register_coder_tools(reg, coder, st, cfg)
    assert names == []
    assert not reg.has("code_task")
    assert "code_task" in reg.degraded()


def test_probe_reports_available_when_backend_binary_resolves(tmp_path, monkeypatch):
    monkeypatch.setattr("kai.coder.shutil.which", lambda name: f"/usr/bin/{name}")
    st = Store(tmp_path / "k.db")
    reg = ToolRegistry()
    cfg = Config()
    coder = Coder(cfg, st, run=FakeStream([result_line()]), git=lambda *a, **k: None)
    names = register_coder_tools(reg, coder, st, cfg)
    assert names == ["code_task"]
    assert reg.has("code_task")
    assert "code_task" not in reg.degraded()


def test_code_task_registered_at_write_local_risk(tmp_path, monkeypatch):
    monkeypatch.setattr("kai.coder.shutil.which", lambda name: f"/usr/bin/{name}")
    st = Store(tmp_path / "k.db")
    reg = ToolRegistry()
    cfg = Config()
    coder = Coder(cfg, st, run=FakeStream([result_line()]), git=lambda *a, **k: None)
    register_coder_tools(reg, coder, st, cfg)
    assert reg.get("code_task").risk == Risk.WRITE_LOCAL


async def test_code_task_via_executor_applies_policy_receipts_audit(workspace_task, monkeypatch):
    monkeypatch.setattr("kai.coder.shutil.which", lambda name: f"/usr/bin/{name}")
    st, tid, ws_root = workspace_task
    audit = Audit(st)
    reg = ToolRegistry()
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    cfg = Config()

    def write_new_file(cwd):  # simulate the coder actually editing the workspace
        (ws_root / "feature.txt").write_text("new feature", encoding="utf-8")

    coder = Coder(cfg, st, run=FakeStream([result_line("added a feature")], side_effect=write_new_file),
                 git=lambda *a, **k: None)
    register_coder_tools(reg, coder, st, cfg)

    res = await ex.execute("code_task", {"task_id": tid, "prompt": "add a feature"}, Ctx(task_id=tid))
    assert res.status == "ok"
    assert res.receipt_id is not None  # C-H5: receipts apply, same as any other WRITE_LOCAL tool
    row = st.conn.execute("select * from audit order by id desc limit 1").fetchone()
    assert row is not None and row["target"] == "code_task" and row["outcome"] == "ok"
    # the branch was actually committed (finish_task ran): its own commit shows up in the task branch's log
    import subprocess
    out = subprocess.run(["git", "-C", str(ws_root), "log", "--oneline", f"task/{tid}"],
                        capture_output=True, text=True, check=True).stdout
    assert f"task {tid}" in out


async def test_code_task_deletion_guard_escalates_and_leaves_branch_uncommitted(workspace_task, monkeypatch):
    monkeypatch.setattr("kai.coder.shutil.which", lambda name: f"/usr/bin/{name}")
    st, tid, ws_root = workspace_task
    (ws_root / "important.txt").write_text("do not delete me", encoding="utf-8")
    finish_task(ws_root, "seed")  # commit important.txt onto master before the coder ever runs

    def delete_important(cwd):
        (ws_root / "important.txt").unlink()

    audit = Audit(st)
    reg = ToolRegistry()
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    cfg = Config()
    coder = Coder(cfg, st, run=FakeStream([result_line("refactored")], side_effect=delete_important),
                 git=lambda *a, **k: None)
    register_coder_tools(reg, coder, st, cfg)

    res = await ex.execute("code_task", {"task_id": tid, "prompt": "refactor the module"}, Ctx(task_id=tid))
    assert res.status == "error"  # NeedsApproval surfaces as a generic handler fault to the caller (documented)
    row = st.conn.execute("select kind, status, ref from approval order by id desc limit 1").fetchone()
    assert row["kind"] == "action" and row["status"] == "pending" and "important.txt" in row["ref"]
    import subprocess
    out = subprocess.run(["git", "-C", str(ws_root), "log", "--oneline", f"task/{tid}"],
                        capture_output=True, text=True, check=True).stdout
    assert f"task {tid}" not in out  # finish_task never ran: nothing was committed over the deletion


async def test_code_task_handler_raises_needs_approval_directly(workspace_task, monkeypatch):
    """Same scenario as above, but calling the tool's handler function directly (bypassing Executor) to prove
    `NeedsApproval` is the actual exception raised, not just an artifact of Executor's own error wrapping."""
    monkeypatch.setattr("kai.coder.shutil.which", lambda name: f"/usr/bin/{name}")
    st, tid, ws_root = workspace_task
    (ws_root / "important.txt").write_text("do not delete me", encoding="utf-8")
    finish_task(ws_root, "seed")

    def delete_important(cwd):
        (ws_root / "important.txt").unlink()

    reg = ToolRegistry()
    cfg = Config()
    coder = Coder(cfg, st, run=FakeStream([result_line("refactored")], side_effect=delete_important),
                 git=lambda *a, **k: None)
    register_coder_tools(reg, coder, st, cfg)
    with pytest.raises(NeedsApproval):
        await reg.get("code_task").handler(task_id=tid, prompt="refactor the module")
