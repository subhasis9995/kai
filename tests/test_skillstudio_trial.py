"""PSK-16: the dry-run trial, the acceptance evaluator and the production loop runner (real AgentLoop + Executor in dry-run)."""
import json

import pytest
from pydantic import BaseModel

from kai.agent_loop import Act, Final, ScriptedModel
from kai.audit import Audit
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.skillstudio.author import Draft
from kai.skillstudio.trial import make_loop_runner, run_trial
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class Txt(BaseModel):
    text: str = ""


def mk(**over) -> Draft:
    d = dict(name="mail-helper", description="d", when_to_use="", examples=["a", "b"], triggers=[], negative_phrases=[], tools=["mail_search", "mail_send"],
             body="1. Search the mail. 2. Show the user, then send.", positive=["a", "b", "c"], negative=["x", "y", "z"], sample_input="reply to Priya",
             acceptance=["calls:mail_search", "not_calls:mail_wipe", "output_has:drafted"], python=None)
    d.update(over)
    return Draft(**d)


class Judge:
    def __init__(self, reply=None):
        self.reply, self.calls = reply if reply is not None else {"pass": True, "reason": "fine"}, []

    async def __call__(self, kind, prompt, **kw):
        self.calls.append((kind, prompt, kw))
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def runner(final="I drafted a reply", steps=None, status="done"):
    async def run(goal, playbook, tools, max_risk):
        return final, steps if steps is not None else [{"tool": "mail_search", "args": {}, "status": "ok", "dry": False}], status
    return run


async def test_all_checks_pass():
    r = await run_trial(mk(), runner(), Judge())
    assert r.ok and [c.ok for c in r.checks] == [True, True, True]


async def test_each_check_kind_can_fail_with_a_reason():
    steps = [{"tool": "mail_wipe", "args": {}, "status": "ok", "dry": True}]
    r = await run_trial(mk(), runner(final="nothing", steps=steps), Judge())
    assert not r.ok and [c.ok for c in r.checks] == [False, False, False]
    assert "mail_search was never called" in r.checks[0].detail and "mail_wipe was called" in r.checks[1].detail
    assert "[trial] check failed: calls:mail_search" in r.notes()
    assert r.would_have() == steps


async def test_an_unfinished_run_is_not_a_pass_even_if_checks_hold():
    r = await run_trial(mk(), runner(status="stalled"), Judge())
    assert not r.ok and "stalled" in r.notes()


async def test_a_crashing_runner_is_a_failed_trial():
    async def boom(*a):
        raise RuntimeError("tool exploded")
    r = await run_trial(mk(), boom, Judge())
    assert not r.ok and "tool exploded" in r.notes()


async def test_judge_check_uses_one_claude_call_with_data_markers():
    j = Judge()
    r = await run_trial(mk(acceptance=["judge: lists three headings"]), runner(), j)
    assert r.ok and len(j.calls) == 1 and j.calls[0][0] == "skill_review" and j.calls[0][2]["ref"] == "skill:mail-helper"
    assert "<answer>" in j.calls[0][1] and "lists three headings" in j.calls[0][1]


async def test_judge_failure_and_unreadable_judge_both_fail():
    assert not (await run_trial(mk(acceptance=["judge: x"]), runner(), Judge({"pass": False, "reason": "no"}))).ok
    assert not (await run_trial(mk(acceptance=["judge: x"]), runner(), Judge("garbage"))).ok


async def test_unrecognised_check_fails():
    r = await run_trial(mk(acceptance=["it works"]), runner(), Judge())
    assert not r.ok and r.checks[0].detail == "not a recognised check"


async def test_python_runs_in_the_sandbox_and_offline_is_unverified():
    ok = await run_trial(mk(python="print(1)"), runner(), Judge(), sandbox=lambda code: {"ok": True, "output": "1", "sandbox": True})
    assert ok.ok and ok.python["ok"]
    bad = await run_trial(mk(python="print(1)"), runner(), Judge(), sandbox=lambda code: {"ok": False, "error": "boom", "sandbox": True})
    assert not bad.ok and "boom" in bad.notes()
    off = await run_trial(mk(python="print(1)"), runner(), Judge())
    assert not off.ok and off.python["reason"] == "unverified"


# ---- the production runner: a real AgentLoop over a real Executor, everything above READ only recorded
@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg, ran = ToolRegistry(), []
    reg.register(Tool("mail_search", "s", Txt, Risk.READ, lambda text: ran.append("search") or "3 mails"))
    reg.register(Tool("mail_send", "m", Txt, Risk.WRITE_EXTERNAL, lambda text: ran.append("send") or "sent"))
    reg.register(Tool("mail_wipe", "w", Txt, Risk.DESTRUCTIVE, lambda text: ran.append("wipe") or "gone"))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return reg, ex, ran, st


async def test_loop_runner_reads_run_writes_are_recorded_and_nothing_else_is_reachable(env):
    reg, ex, ran, st = env
    model = ScriptedModel([Act("mail_search", {"text": "priya"}), Act("mail_send", {"text": "hi"}), Act("mail_wipe", {"text": "all"}),
                           Final("I drafted a reply")])
    final, steps, status = await make_loop_runner(model, ex, reg)("reply to Priya", "1. search 2. send", ["mail_search", "mail_send"], "WRITE_EXTERNAL")
    assert status == "done" and final == "I drafted a reply"
    assert ran == ["search"]                                   # the send was only recorded, the wipe was outside the skill's tools
    by = {s["tool"]: s for s in steps}
    assert by["mail_search"]["dry"] is False and by["mail_send"]["dry"] is True and by["mail_wipe"]["status"] == "denied"
    assert st.conn.execute("select count(*) from review").fetchone()[0] == 0 and st.conn.execute("select count(*) from receipt").fetchone()[0] == 0


async def test_a_skill_with_no_tools_is_held_to_read_only(env):
    reg, ex, ran, _ = env
    model = ScriptedModel([Act("mail_send", {"text": "x"}), Final("done")])
    _, steps, _ = await make_loop_runner(model, ex, reg)("g", "p", [], "READ")
    assert ran == [] and steps[0]["status"] == "denied"
