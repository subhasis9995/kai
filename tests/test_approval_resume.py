"""Approval interrupt and resume through `Executor.resolve` (RT-05, PRT-07, PRF-41)."""
import pytest
from pydantic import BaseModel

from kai.agent_loop import APPROVED_NOTE, Act, Final, ScriptedModel
from kai.agent_runner import AgentRunner, ResumeState, history_from_steps
from kai.agent_steps import AWAITING, COMPLETED, DENIED, FAILED, AgentStepStore
from kai.executor import ExecResult
from kai.policy import Ctx
from kai.store import Store
from kai.taint import TaintTracker
from kai.tools_registry import Risk, Tool, ToolRegistry

pytestmark = pytest.mark.fast


class P(BaseModel):
    model_config = {"extra": "allow"}


class FakeExecutor:
    """`execute` opens a review for send_payment; `resolve` is the only way the reviewed action runs."""

    def __init__(self):
        self.calls, self.resolved = [], []
        self.reviews = 0
        self.resolve_result = None

    async def execute(self, tool, args, ctx=None, tracker=None):
        self.calls.append((tool, args, ctx, tracker))
        if tool in ("send_payment", "send_mail"):
            self.reviews += 1
            return ExecResult("review", review_id=f"rev_{self.reviews}", reason=f"{tool} needs approval")
        if tool == "fetch_page":
            return ExecResult("ok", "x" * 9000)
        return ExecResult("ok", f"executed {tool}")

    async def resolve(self, review_id, approve, *, ctx=None, **kw):
        self.resolved.append((review_id, approve, ctx))
        if not approve:
            return ExecResult("denied", review_id=review_id, reason="rejected by user")
        return self.resolve_result or ExecResult("ok", f"paid ({review_id})", review_id=review_id)


def _reg():
    reg = ToolRegistry()
    reg.register(Tool("check_balance", "check balance", P, Risk.READ, lambda **kw: "balance ok"))
    reg.register(Tool("fetch_page", "fetch", P, Risk.READ, lambda **kw: "page"))
    reg.register(Tool("send_payment", "send payment", P, Risk.FINANCIAL, lambda **kw: "paid"))
    reg.register(Tool("send_mail", "send mail", P, Risk.WRITE_EXTERNAL, lambda **kw: "sent"))
    return reg


class Saved:
    """Stands in for Phase 2's `agent_run` row: what the run saved at the pause."""

    def __init__(self, goal, ctx, tracker, pinned, max_steps=25):
        self.goal, self.ctx, self.tracker, self.pinned, self.max_steps = goal, ctx, tracker, pinned, max_steps
        self.steps_used = 0
        self.loaded = []

    async def load(self, run_id):
        self.loaded.append(run_id)
        return ResumeState(goal=self.goal, ctx=self.ctx, tracker=self.tracker, pinned=list(self.pinned),
                           steps_used=self.steps_used, max_steps=self.max_steps)


def _setup(tmp_path):
    steps = AgentStepStore(Store(tmp_path / "kai.db"))
    ex = FakeExecutor()
    return steps, ex, AgentRunner(steps, ex, _reg())


async def test_interrupt_then_resume_uses_resolve_and_keeps_state(tmp_path):
    steps, ex, runner = _setup(tmp_path)
    ctx, tracker = Ctx(user_text="Pay vendor", task_id=7), TaintTracker()
    tracker.tainted, tracker.sources = True, ["web:evil.example"]
    res = await runner.run("run_1", "Pay vendor", ScriptedModel([Act("check_balance", {"acct": "1"}),
                                                                  Act("send_payment", {"amount": 100})]),
                           pinned=["CONVERSATION: pay the vendor 100"], ctx=ctx, tracker=tracker)
    assert res.status == "awaiting_review" and res.review_id == "rev_1"
    open_step = await steps.awaiting("run_1")
    assert open_step["status"] == AWAITING and open_step["review_id"] == "rev_1"
    assert open_step["action"]["tool"] == "send_payment" and open_step["step_index"] == 2
    assert (await steps.steps("run_1"))[0]["status"] == COMPLETED

    saved = Saved("Pay vendor", ctx, tracker, ["CONVERSATION: pay the vendor 100"])
    saved.steps_used = res.steps
    model_2 = ScriptedModel([Final("payment completed")])
    restarted = AgentRunner(steps, ex, _reg())   # a new process: nothing but the store and the saved row
    res_2 = await restarted.resume("run_1", approved=True, model=model_2, load_state=saved.load)

    assert res_2.status == "done" and res_2.final == "payment completed"
    assert ex.resolved == [("rev_1", True, ctx)]                    # settled through resolve with the saved Ctx
    assert [c[0] for c in ex.calls] == ["check_balance", "send_payment"]   # never execute()d a second time
    assert ex.reviews == 1                                          # so no second review card
    step_2 = (await steps.steps("run_1"))[1]
    assert step_2["status"] == COMPLETED and step_2["result"]["approved"] is True
    seen = model_2.seen[0]
    i = seen.index('ACTION send_payment {"amount": 100}')
    assert seen[i + 1].startswith(APPROVED_NOTE)                     # the loop will never repeat it
    assert seen[i + 2].startswith("RESULT paid")


async def test_resume_passes_goal_pinned_ctx_and_taint_to_the_loop(tmp_path, monkeypatch):
    steps, ex, runner = _setup(tmp_path)
    ctx, tracker = Ctx(user_text="Pay vendor"), TaintTracker()
    tracker.tainted = True
    await runner.run("run_s", "Pay vendor", ScriptedModel([Act("send_payment", {"amount": 5})]), ctx=ctx, tracker=tracker)
    got = {}
    import kai.agent_loop as al

    async def fake_run(self, goal, ctx=None, tracker=None, history=None, tools_filter=None, pinned=None):
        got.update(goal=goal, ctx=ctx, tracker=tracker, pinned=pinned, max_steps=self.max_steps)
        return al.LoopResult("done", "ok", list(history or []), steps=0)
    monkeypatch.setattr(al.AgentLoop, "run", fake_run)
    saved = Saved("Pay vendor", ctx, tracker, ["PINNED line"], max_steps=10)
    saved.steps_used = 1
    await runner.resume("run_s", approved=True, model=ScriptedModel([]), load_state=saved.load)
    assert got["goal"] == "Pay vendor"
    assert got["ctx"] is ctx and got["tracker"] is tracker and got["tracker"].tainted
    assert got["pinned"] == ["PINNED line"]
    assert got["max_steps"] == 9                                    # the remaining budget only


async def test_second_review_in_the_continued_run_can_be_resumed(tmp_path):
    steps, ex, runner = _setup(tmp_path)
    ctx, tracker = Ctx(user_text="pay then mail"), TaintTracker()
    r1 = await runner.run("run_2", "pay then mail", ScriptedModel([Act("send_payment", {"amount": 1})]), ctx=ctx, tracker=tracker)
    saved = Saved("pay then mail", ctx, tracker, [])
    saved.steps_used = r1.steps
    r2 = await runner.resume("run_2", approved=True, model=ScriptedModel([Act("send_mail", {"to": "a"})]), load_state=saved.load)
    assert r2.status == "awaiting_review" and r2.review_id == "rev_2"
    assert r2.steps == 2                                            # total steps of the run, saved as steps_used
    assert [s["step_index"] for s in await steps.steps("run_2")] == [1, 2]   # indexes continue
    assert (await steps.awaiting("run_2"))["review_id"] == "rev_2"
    saved.steps_used = r2.steps
    r3 = await runner.resume("run_2", approved=True, model=ScriptedModel([Final("all done")]), load_state=saved.load)
    assert r3.status == "done"
    assert [s["status"] for s in await steps.steps("run_2")] == [COMPLETED, COMPLETED]


async def test_denial_resolves_as_rejected_and_stops(tmp_path):
    steps, ex, runner = _setup(tmp_path)
    ctx, tracker = Ctx(user_text="Pay"), TaintTracker()
    await runner.run("run_3", "Pay", ScriptedModel([Act("send_payment", {"amount": 50})]), ctx=ctx, tracker=tracker)
    res = await runner.resume("run_3", approved=False, model=ScriptedModel([]), load_state=Saved("Pay", ctx, tracker, []).load)
    assert res.status == "denied"
    assert ex.resolved == [("rev_1", False, ctx)]
    assert (await steps.latest("run_3"))["status"] == DENIED
    with pytest.raises(ValueError):   # nothing left to resume
        await runner.resume("run_3", approved=True, model=ScriptedModel([]), load_state=Saved("Pay", ctx, tracker, []).load)


async def test_already_resolved_review_is_not_resolved_again(tmp_path):
    steps, ex, runner = _setup(tmp_path)
    ctx, tracker = Ctx(user_text="Pay"), TaintTracker()
    await runner.run("run_4", "Pay", ScriptedModel([Act("send_payment", {"amount": 50})]), ctx=ctx, tracker=tracker)
    res = await runner.resume("run_4", approved=True, model=ScriptedModel([Final("ok")]),
                              load_state=Saved("Pay", ctx, tracker, []).load, resolved=ExecResult("ok", "paid by the UI"))
    assert res.status == "done"
    assert ex.resolved == []                                        # the review API already ran resolve


async def test_failed_approved_action_is_recorded_failed_and_not_retried(tmp_path):
    steps, ex, runner = _setup(tmp_path)
    ex.resolve_result = ExecResult("uncertain", reason="timeout")
    ctx, tracker = Ctx(user_text="Pay"), TaintTracker()
    await runner.run("run_5", "Pay", ScriptedModel([Act("send_payment", {"amount": 50})]), ctx=ctx, tracker=tracker)
    model = ScriptedModel([Final("never asked")])
    res = await runner.resume("run_5", approved=True, model=model, load_state=Saved("Pay", ctx, tracker, []).load)
    assert res.status == "error"
    assert model.seen == []
    assert (await steps.latest("run_5"))["status"] == FAILED


async def test_failed_steps_are_recorded_failed(tmp_path):
    steps, _, _ = _setup(tmp_path)

    class ErrEx(FakeExecutor):
        async def execute(self, tool, args, ctx=None, tracker=None):
            return ExecResult("error", reason="boom", error_code="TOOL_FAILED")
    runner = AgentRunner(steps, ErrEx(), _reg())
    await runner.run("run_6", "x", ScriptedModel([Act("check_balance", {}), Final("gave up")]),
                     ctx=Ctx(user_text="x"), tracker=TaintTracker())
    s = (await steps.steps("run_6"))[0]
    assert s["status"] == FAILED and s["result"]["error_code"] == "TOOL_FAILED"


async def test_no_budget_left_stops_without_a_model_call(tmp_path):
    steps, ex, runner = _setup(tmp_path)
    ctx, tracker = Ctx(user_text="Pay"), TaintTracker()
    await runner.run("run_7", "Pay", ScriptedModel([Act("send_payment", {"amount": 1})]), ctx=ctx, tracker=tracker)
    saved = Saved("Pay", ctx, tracker, [], max_steps=1)
    saved.steps_used = 1
    model = ScriptedModel([Final("x")])
    res = await runner.resume("run_7", approved=True, model=model, load_state=saved.load)
    assert res.status == "max_steps" and model.seen == []


def test_history_rebuild_skips_denied_and_awaiting_and_caps_results():
    rows = [
        {"status": COMPLETED, "action": {"tool": "fetch_page", "args": {}}, "result": {"observation": "y" * 9000}},
        {"status": DENIED, "action": {"tool": "send_mail", "args": {}}, "result": {"observation": "DENIED: no"}},
        {"status": COMPLETED, "action": {"tool": "send_payment", "args": {"a": 1}}, "result": {"observation": "paid", "approved": True}},
        {"status": AWAITING, "action": {"tool": "send_mail", "args": {"b": 2}}, "result": None},
    ]
    h = history_from_steps(rows)
    assert h[0] == "ACTION fetch_page {}"
    assert len(h[1]) == len("RESULT ") + 6000
    assert h[2:] == ['ACTION send_payment {"a": 1}', f"{APPROVED_NOTE} and the action was performed", "RESULT paid"]
