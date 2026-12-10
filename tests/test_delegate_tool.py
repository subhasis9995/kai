"""PX-10 / X-D1, X-D10, X-D12: `delegate*` tools - probe-gated registration, risk by mode, real Executor stack, MCP default."""
import pytest
from tests.test_delegate import FakeBus, FakeRun, ev

from kai.audit import Audit
from kai.config import Config
from kai.delegate import Delegate, register_delegate_tools
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.mcp.server import McpServer
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry, Untrusted
from kai.usage import Ledger

NAMES = {"delegate", "delegate_continue", "delegate_status", "delegate_cancel"}


@pytest.fixture
def stack(tmp_path, monkeypatch):
    st = Store(tmp_path / "d.db")
    root = tmp_path / "proj"
    root.mkdir()
    st.set_setting("delegate.roots", [str(root)])
    monkeypatch.setattr(Delegate, "probe", lambda self: True)
    audit = Audit(st)
    reg = ToolRegistry()
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    d = Delegate(Config(), st, ledger=Ledger(st), run=FakeRun(), bus=FakeBus(), audit=audit)
    register_delegate_tools(reg, d)
    return st, root, reg, ex, d


def test_probe_false_registers_nothing_and_reports_degraded(tmp_path):
    st = Store(tmp_path / "d.db")
    reg = ToolRegistry()
    d = Delegate(Config(claude_bin="definitely-not-a-real-claude-binary"), st)
    assert register_delegate_tools(reg, d) == []
    assert not NAMES & {t.name for t in reg.list()}
    assert NAMES <= set(reg.degraded())


def test_registers_all_four_tools_when_probe_passes(stack):
    st, root, reg, ex, d = stack
    assert {t.name for t in reg.list()} >= NAMES


def test_risk_follows_mode_and_destructive_prompts_escalate(stack):
    st, root, reg, ex, d = stack
    tool = reg.get("delegate") if hasattr(reg, "get") else next(t for t in reg.list() if t.name == "delegate")
    eff = lambda **a: tool.effective({"cwd": "x", **a}).risk  # noqa: E731
    assert eff(prompt="read it", mode="plan") == Risk.READ
    assert eff(prompt="fix bug", mode="edit") == Risk.WRITE_LOCAL
    assert eff(prompt="run tests", mode="shell") == Risk.WRITE_EXTERNAL
    assert eff(prompt="then delete the old folder", mode="edit") == Risk.DESTRUCTIVE
    assert eff(prompt="delete everything", mode="plan") == Risk.READ  # plan mode cannot delete


async def test_plan_mode_runs_through_executor_and_status_is_untrusted(stack):
    st, root, reg, ex, d = stack
    res = await ex.execute("delegate", {"prompt": "summarize", "cwd": str(root)}, ctx=Ctx(actor="user", user_text="go"))
    assert res.status == "ok", res
    job_id = res.value["job_id"]
    await d.wait(job_id)
    status = await ex.execute("delegate_status", {"job_id": job_id}, ctx=Ctx(actor="user", user_text="go"))
    assert status.status == "ok"
    assert isinstance(status.value, Untrusted) and "all done" in status.value.text


async def test_shell_mode_needs_review_and_does_not_start_a_job(stack):
    st, root, reg, ex, d = stack
    res = await ex.execute("delegate", {"prompt": "run it", "cwd": str(root), "mode": "shell"},
                           ctx=Ctx(actor="user", user_text="go"))
    assert res.status == "review"
    assert d.list() == []


async def test_cwd_outside_roots_is_denied_through_executor(stack, tmp_path):
    st, root, reg, ex, d = stack
    other = tmp_path / "other"
    other.mkdir()
    res = await ex.execute("delegate", {"prompt": "x", "cwd": str(other)}, ctx=Ctx(actor="user", user_text="go"))
    assert res.status != "ok"
    assert d.list() == []


async def test_cancel_and_continue_tools(stack):
    st, root, reg, ex, d = stack
    first = (await ex.execute("delegate", {"prompt": "a", "cwd": str(root)}, ctx=Ctx(actor="user", user_text="x"))).value
    await d.wait(first["job_id"])
    cont = await ex.execute("delegate_continue", {"job_id": first["job_id"], "prompt": "more"},
                            ctx=Ctx(actor="user", user_text="x"))
    assert cont.status == "ok" and cont.value["resumed_from"] == first["job_id"]
    await d.wait(cont.value["job_id"])
    gone = await ex.execute("delegate_cancel", {"job_id": cont.value["job_id"]}, ctx=Ctx(actor="user", user_text="x"))
    assert gone.status != "ok"  # already finished -> conflict, not a silent success


async def test_mcp_server_hides_delegate_tools_by_default(stack):
    st, root, reg, ex, d = stack
    server = McpServer(registry=reg, store=st)
    listed = await server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert not NAMES & {t["name"] for t in listed["result"]["tools"]}
    called = await server.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                      "params": {"name": "delegate", "arguments": {"prompt": "x", "cwd": str(root)}}})
    assert called["result"]["isError"] is True and "not exposed" in called["result"]["content"][0]["text"]


async def test_mcp_server_exposes_delegate_when_explicitly_chosen(stack):
    st, root, reg, ex, d = stack
    st.set_setting("mcp_server.exposed_tools", ["delegate_status"])
    server = McpServer(registry=reg, store=st)
    listed = await server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert {t["name"] for t in listed["result"]["tools"]} == {"delegate_status"}


async def test_error_result_does_not_leak_into_a_success(stack):
    st, root, reg, ex, d = stack
    d.run_cmd = FakeRun(lines=[ev(type="result", subtype="error_during_execution", is_error=True, result="nope")], rc=1)
    res = await ex.execute("delegate", {"prompt": "x", "cwd": str(root)}, ctx=Ctx(actor="user", user_text="go"))
    done = await d.wait(res.value["job_id"])
    assert done["status"] == "failed"


def test_services_builds_the_delegate_component(tmp_path, monkeypatch):
    import dataclasses

    from kai.config import load_config
    from kai.services import get_services

    monkeypatch.setattr(Delegate, "probe", lambda self: True)
    cfg = dataclasses.replace(load_config(), home=tmp_path)
    svc = get_services(cfg, Store(tmp_path / "k.db"))
    assert svc.delegate is not None
    assert NAMES <= {t.name for t in svc.hands.registry.list()}
