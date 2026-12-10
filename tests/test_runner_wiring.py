"""PRF-50: the runtime runner wired into the production run paths (chat, browser, desktop) - written by reading, not run.

Covers the pieces each path relies on: a review the API already settled is never resolved again (read back from its row),
the browser's own history convention (`history_has_steps`, `keep_going`, `budget`), steps a Cognition-driven loop executed
are adopted into the log so the pause resumes through the runner, the review API hands its ExecResult to hooks that take
`resolved=`, the browser compactor keeps pinned lines, and a scope survives a pause in `ctx_json`."""
import json

import pytest
from pydantic import BaseModel

from kai.agent_loop import APPROVED_NOTE, Act, Final, ScriptedModel
from kai.agent_runner import AgentRunner, ResumeState, outcome_of_review
from kai.agent_scope import AgentScope, scope_dict, scope_from
from kai.agent_steps import AWAITING, COMPLETED, DENIED, AgentStepStore
from kai.browser.memory import compact_browser
from kai.executor import ExecResult
from kai.hands_api import _resolved_kw
from kai.policy import Ctx
from kai.store import Store
from kai.taint import TaintTracker
from kai.tools_registry import Risk, Tool, ToolRegistry

pytestmark = pytest.mark.fast


class P(BaseModel):
    model_config = {"extra": "allow"}


class Reviews:
    def __init__(self, rows):
        self.rows = rows

    async def get(self, rid):
        return dict(self.rows[rid], id=rid)


class Ex:
    """`execute` opens a review for send_mail; `reviews` is the review table the API already wrote to."""

    def __init__(self, rows=None):
        self.calls, self.resolved = [], []
        self.reviews = Reviews(rows or {})

    async def execute(self, tool, args, ctx=None, tracker=None):
        self.calls.append(tool)
        if tool == "send_mail":
            return ExecResult("review", review_id="rev_1", reason="send_mail needs approval")
        return ExecResult("ok", f"did {tool}")

    async def resolve(self, review_id, approve, *, ctx=None, **kw):
        self.resolved.append((review_id, approve))
        return ExecResult("ok", "sent", review_id=review_id)


def _reg():
    reg = ToolRegistry()
    reg.register(Tool("read_inbox", "read", P, Risk.READ, lambda **kw: "inbox"))
    reg.register(Tool("send_mail", "send", P, Risk.WRITE_EXTERNAL, lambda **kw: "sent"))
    return reg


async def _paused(tmp_path, rows):
    steps = AgentStepStore(Store(tmp_path / "kai.db"))
    ex = Ex(rows)
    runner = AgentRunner(steps, ex, _reg())
    res = await runner.run("r1", "Mail Bob", ScriptedModel([Act("read_inbox"), Act("send_mail", {"to": "bob"})]),
                           ctx=Ctx(user_text="Mail Bob"), tracker=TaintTracker())
    assert res.status == "awaiting_review"
    return steps, ex, runner, res


async def test_a_review_the_api_already_executed_is_read_back_not_resolved_again(tmp_path):
    steps, ex, runner, res = await _paused(tmp_path, {"rev_1": {"status": "executed", "result": "sent ok"}})
    state = ResumeState("Mail Bob", Ctx(user_text="Mail Bob"), TaintTracker(), steps_used=res.steps)
    model = ScriptedModel([Final("mailed")])
    out = await runner.resume("r1", approved=True, model=model, load_state=lambda _r: state)
    assert out.status == "done" and ex.resolved == []
    assert (await steps.steps("r1"))[1]["status"] == COMPLETED


def test_outcome_of_review_maps_every_decided_status():
    assert outcome_of_review({"id": "a", "status": "executed", "result": "x"}).status == "ok"
    assert outcome_of_review({"id": "a", "status": "uncertain"}).status == "uncertain"
    assert outcome_of_review({"id": "a", "status": "failed", "result": "boom"}).status == "error"
    assert outcome_of_review({"id": "a", "status": "failed", "result": "paused"}).error_code == "POLICY_DENIED"
    assert outcome_of_review({"id": "a", "status": "rejected"}).status == "denied"
    assert outcome_of_review({"id": "a", "status": "expired"}).status == "denied"


async def test_browser_convention_keeps_its_history_and_keeps_going_after_a_rejection(tmp_path):
    steps, ex, runner, res = await _paused(tmp_path, {"rev_1": {"status": "rejected"}})
    hist = list(res.history)   # the browser saves the loop's own history, ending in the REVIEW_REQUIRED line
    state = ResumeState("Mail Bob", Ctx(user_text="Mail Bob"), TaintTracker(), history=hist,
                        history_has_steps=True, keep_going=True, budget=3)
    model = ScriptedModel([Final("ok, not sending")])
    out = await runner.resume("r1", approved=False, model=model, load_state=lambda _r: state)
    assert out.status == "done" and ex.resolved == []
    seen = model.seen[0]
    assert seen[:len(hist)] == hist                                    # nothing rebuilt or dropped
    assert "did not approve" in seen[len(hist)] and "do not retry" in seen[len(hist)]
    assert (await steps.steps("r1"))[1]["status"] == DENIED


async def test_browser_convention_marks_an_approved_action_so_the_loop_never_repeats_it(tmp_path):
    steps, ex, runner, res = await _paused(tmp_path, {"rev_1": {"status": "executed", "result": "sent"}})
    state = ResumeState("Mail Bob", Ctx(user_text="Mail Bob"), TaintTracker(), history=list(res.history),
                        history_has_steps=True, keep_going=True, budget=3)
    model = ScriptedModel([Final("sent")])
    await runner.resume("r1", approved=True, model=model, load_state=lambda _r: state)
    seen = model.seen[0]
    i = seen.index('ACTION send_mail {"to": "bob"}')
    assert any(line.startswith(APPROVED_NOTE) for line in seen[i + 1:i + 3])


async def test_adopted_steps_from_a_cognition_loop_resume_through_the_runner(tmp_path):
    steps = AgentStepStore(Store(tmp_path / "kai.db"))
    ex = Ex({"rev_9": {"status": "executed", "result": "sent"}})
    runner = AgentRunner(steps, ex, _reg())
    last = await runner.adopt("chat_1", [
        {"tool": "read_inbox", "args": {}, "status": "ok", "observation": "inbox"},
        {"tool": "send_mail", "args": {"to": "bob"}, "status": "review", "review_id": "rev_9",
         "observation": "REVIEW_REQUIRED (review rev_9): send_mail needs approval"},
    ])
    assert last == 2
    open_step = await steps.awaiting("chat_1")
    assert open_step["status"] == AWAITING and open_step["review_id"] == "rev_9"
    state = ResumeState("Mail Bob", Ctx(user_text="Mail Bob"), TaintTracker(), steps_used=2)
    model = ScriptedModel([Final("mailed bob")])
    out = await runner.resume("chat_1", approved=True, model=model, load_state=lambda _r: state)
    assert out.status == "done" and out.final == "mailed bob" and ex.calls == []   # nothing re-executed
    assert model.seen[0][0] == "ACTION read_inbox {}"


def test_review_api_hands_its_result_only_to_hooks_that_take_it():
    res = ExecResult("ok", "x")

    def old(rid):
        return rid

    def new(rid, resolved=None):
        return resolved

    def anykw(rid, **kw):
        return kw

    assert _resolved_kw(old, res) == {}
    assert _resolved_kw(new, res) == {"resolved": res}
    assert _resolved_kw(anykw, res) == {"resolved": res}


def test_browser_compactor_keeps_pinned_lines_whole():
    pins = [f"NOTE pinned {i}" for i in range(12)]
    hist = [*pins, "ACTION browser_open {}", "RESULT ok", "NOTE later"]
    text = compact_browser(hist)
    assert all(p in text for p in pins) and "NOTE later" in text


def test_scope_survives_a_pause_in_ctx_json():
    scope = AgentScope("mail_reader", persona_prompt="You only read mail.", allowed_tools=frozenset({"mail_search"}),
                       risk_ceiling=Risk.READ)
    back = scope_from(json.loads(json.dumps(scope_dict(scope))))
    assert back == scope
    assert scope_from(None) is None and scope_from({"scope_id": "x", "risk_ceiling": "NOPE"}).risk_ceiling == Risk.READ


def test_chat_pause_saves_scope_and_live_for_the_resume():
    import kai.chat  # noqa: F401 - initialize chat before _chat_answer to avoid circular import
    from kai._chat_answer import _ChatAnswerMixin
    scope = AgentScope("s", allowed_tools=frozenset({"web_search"}), risk_ceiling=Risk.READ)
    cols = _ChatAnswerMixin._resume_state("sid", "goal", ["ACTION web_search {}"], ["web_search"], "", None,
                                          journey_id="", live=True, scope=scope)
    cj = json.loads(cols["ctx_json"])
    assert cj["live"] is True and scope_from(cj["scope"]) == scope and cols["steps_used"] == 1
