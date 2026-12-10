"""PS-01 / S-T1: delegate `research` mode - read-only files plus web search and page fetch, no shell, no edits (fake CLI, nothing is spent)."""
import pytest
from tests.test_delegate import FakeRun, env, make  # noqa: F401

from kai.audit import Audit
from kai.config import Config
from kai.delegate import Delegate, build_cmd, register_delegate_tools
from kai.errors import Validation
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry


def allowed(cmd):
    i = cmd.index("--allowedTools") + 1
    out = []
    while i < len(cmd) and not cmd[i].startswith("--"):
        out.append(cmd[i])
        i += 1
    return out


def denied(cmd):
    i = cmd.index("--disallowedTools") + 1
    out = []
    while i < len(cmd) and not cmd[i].startswith("--"):
        out.append(cmd[i])
        i += 1
    return out


# ---- PS-01 delegate research mode --------------------------------------------------------------------------------

def test_research_mode_adds_web_tools_and_still_denies_writes_and_shell():
    cmd = build_cmd(Config(), "/stock-analysis X", "research", 2.0)
    assert {"WebSearch", "WebFetch", "Skill", "Read"} <= set(allowed(cmd))
    assert not {"Bash", "Edit", "Write"} & set(allowed(cmd))
    assert {"Bash", "Edit", "Write", "NotebookEdit"} <= set(denied(cmd))
    assert "--dangerously-skip-permissions" not in cmd
    assert "--permission-mode" not in cmd   # nothing is auto-accepted


def test_plan_mode_is_unchanged_and_has_no_web_tools():
    cmd = build_cmd(Config(), "x", "plan", 1.0)
    assert not {"WebSearch", "WebFetch"} & set(allowed(cmd))


def test_unknown_mode_still_rejected():
    with pytest.raises(Validation):
        build_cmd(Config(), "x", "wander", 1.0)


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
    run = FakeRun()
    d = Delegate(Config(), st, run=run, audit=audit)
    register_delegate_tools(reg, d)
    return st, root, reg, ex, d, run


async def test_delegate_tool_accepts_research_mode_with_local_write_risk(stack):
    st, root, reg, ex, d, run = stack
    tool = next(t for t in reg.list() if t.name == "delegate")
    assert tool.effective({"cwd": "x", "prompt": "look up the news", "mode": "research"}).risk == Risk.WRITE_LOCAL   # web egress + spend: a tainted run is reviewed
    res = await ex.execute("delegate", {"prompt": "look up the news", "cwd": str(root), "mode": "research"},
                           ctx=Ctx(actor="user", user_text="go"))
    assert res.status == "ok" and res.value["mode"] == "research"
    await d.wait(res.value["job_id"])
    assert "WebSearch" in allowed(run.calls[-1]["cmd"])
