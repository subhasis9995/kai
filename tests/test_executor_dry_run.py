"""PSK-04: dry-run policy mode. Reads run for real; anything above READ is recorded as 'would call' and never executed,
never reviewed, never receipted. One policy engine: the mode is a `Ctx` flag the Executor honours, not a side door."""
import pytest
from pydantic import BaseModel

from kai.audit import Audit
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class Txt(BaseModel):
    text: str = ""


class Mail(BaseModel):
    to: str
    body: str = ""


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    ran = []
    reg.register(Tool("read_it", "r", Txt, Risk.READ, lambda text: ran.append("read") or f"data:{text}"))
    reg.register(Tool("note", "n", Txt, Risk.WRITE_LOCAL, lambda text: ran.append("note") or "saved"))
    reg.register(Tool("mail_send", "m", Mail, Risk.WRITE_EXTERNAL, lambda to, body: ran.append("send") or "sent"))
    reg.register(Tool("wipe", "w", Txt, Risk.DESTRUCTIVE, lambda text: ran.append("wipe") or "gone"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    ex.ran, ex.st_ = ran, st
    return ex


def test_read_tools_still_run_in_dry_run(env):
    r = env.execute("read_it", {"text": "x"}, Ctx(dry_run=True))
    assert r.ok and r.value == "data:x" and env.ran == ["read"]


@pytest.mark.parametrize("tool,args", [("note", {"text": "t"}), ("mail_send", {"to": "a@b.c"}), ("wipe", {"text": "t"})])
def test_writes_are_recorded_not_executed(env, tool, args):
    log = []
    r = env.execute(tool, args, Ctx(dry_run=True, dry_log=log))
    assert r.ok and r.dry_run is True and r.receipt_id is None and r.review_id is None
    assert "dry run" in str(r.value).lower() and tool in str(r.value)
    assert env.ran == []                      # the handler never ran
    assert log == [{"tool": tool, "args": args, "risk": env.reg.get(tool).risk.name}]


def test_dry_run_creates_no_review_and_no_receipt(env):
    env.execute("mail_send", {"to": "a@b.c"}, Ctx(dry_run=True))
    assert env.st_.conn.execute("select count(*) from review").fetchone()[0] == 0
    assert env.st_.conn.execute("select count(*) from receipt").fetchone()[0] == 0


def test_normal_mode_unchanged(env):
    r = env.execute("note", {"text": "t"}, Ctx())
    assert r.ok and r.dry_run is False and env.ran == ["note"]


def test_dry_run_flag_is_per_call_not_sticky(env):
    env.execute("note", {"text": "t"}, Ctx(dry_run=True))
    r = env.execute("note", {"text": "t"}, Ctx())
    assert env.ran == ["note"] and r.dry_run is False


def test_unknown_tool_and_bad_args_still_error_in_dry_run(env):
    assert env.execute("nope", {}, Ctx(dry_run=True)).status == "error"
    assert env.execute("mail_send", {}, Ctx(dry_run=True)).status == "error"   # `to` missing


def test_scope_still_applies_in_dry_run(env):
    from kai.agent_scope import AgentScope
    scope = AgentScope(scope_id="s", allowed_tools=frozenset({"read_it"}), risk_ceiling=Risk.READ)
    r = env.execute("note", {"text": "t"}, Ctx(dry_run=True, scope=scope))
    assert r.status == "denied"
