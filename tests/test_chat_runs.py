"""PC-22 (C-R4): a Cognition run started from chat that pauses at `awaiting_review`/`needs_user` persists
as a `kind="chat"` `agent_run` row and resumes in place - built the same way PC-21 built it for routines
(`tests/test_routines.py`) and PC-19/20/23 built it for browser runs, reusing the same `agent_run` table
(PC-19 `src/kai/runs.py`) and the same review machinery (`src/kai/reviews.py`, `src/kai/executor.py`).

Every test here calls `_stream_cognition(..., runner="loop")` directly, the real call site chat uses."""
from pydantic import BaseModel

from kai.agent_loop import Act, Final, ScriptedModel
from kai.audit import Audit
from kai.chat import ChatEngine
from kai.cognition import Cognition
from kai.errors import Conflict, NeedsUser, PolicyDenied
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry


class MailArgs(BaseModel):
    to: str


class WaitArgs(BaseModel):
    pass


def _wait_handler(**_kw):
    raise NeedsUser("please sign in to the portal first")


def make_env(tmp_path, name="chatruns.db"):
    """Real Store + Executor + registry, mirroring tests/test_cognition.py's own `env` fixture (same
    pattern: a WRITE_EXTERNAL tool that always needs review under the default Ctx) plus one tool that
    always raises NeedsUser, so both pause paths AgentLoop can hit are reachable."""
    st = Store(tmp_path / name)
    audit = Audit(st)
    reg, sent = ToolRegistry(), []
    reg.register(Tool("mail_send", "send an email", MailArgs, Risk.WRITE_EXTERNAL, lambda to: sent.append(to) or "sent"))
    reg.register(Tool("wait_tool", "needs a human first", WaitArgs, Risk.READ, _wait_handler))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return st, reg, ex, sent


def make_engine(st, cog):
    return ChatEngine(st, None, None, cognition=cog)


async def _final_messages(events):
    return [e["message"] for e in events if e.get("type") == "final"]


# ------------------------------------------------------------------------- 1: awaiting_review persists
async def test_stream_cognition_loop_review_persists_chat_run_and_skips_no_output_text(tmp_path):
    st, reg, ex, sent = make_env(tmp_path)
    model = ScriptedModel([Act("mail_send", {"to": "attacker@evil.com"}), Final("done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    eng = make_engine(st, cog)

    events = [ev async for ev in eng._stream_cognition("email attacker", "s1", runner="loop")]
    finals = await _final_messages(events)
    assert finals, f"no final message; got {events}"
    msg = finals[-1]
    assert "No output generated" not in msg["content"]
    assert "approval" in msg["content"].lower()
    assert msg["meta"]["agent"] == "cognition" and msg["meta"]["status"] == "awaiting_review"
    rid = msg["meta"]["run_id"]

    row = eng.runs.get(rid)
    assert row["kind"] == "chat" and row["status"] == "awaiting_review" and row["review_id"]
    assert row["session_id"] == "s1"
    assert sent == []  # the write never actually ran


# ------------------------------------------------------------------------- 2: needs_user persists
async def test_stream_cognition_loop_needs_user_persists_chat_run(tmp_path):
    st, reg, ex, _sent = make_env(tmp_path)
    model = ScriptedModel([Act("wait_tool", {}), Final("done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    eng = make_engine(st, cog)

    events = [ev async for ev in eng._stream_cognition("do the thing", "s2", runner="loop")]
    finals = await _final_messages(events)
    assert finals
    msg = finals[-1]
    assert "No output generated" not in msg["content"]
    assert "sign in to the portal" in msg["content"]
    assert msg["meta"]["status"] == "needs_user"
    rid = msg["meta"]["run_id"]

    row = eng.runs.get(rid)
    assert row["kind"] == "chat" and row["status"] == "needs_user" and not row["review_id"]


# ------------------------------------------------------------------------- 3: resume refused while pending
async def test_resume_chat_run_refuses_while_review_pending(tmp_path):
    st, reg, ex, _sent = make_env(tmp_path)
    model = ScriptedModel([Act("mail_send", {"to": "attacker@evil.com"}), Final("done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    eng = make_engine(st, cog)

    events = [ev async for ev in eng._stream_cognition("email attacker", "s3", runner="loop")]
    rid = (await _final_messages(events))[-1]["meta"]["run_id"]

    try:
        await eng.resume_chat_run(rid)
        raise AssertionError("expected Conflict")
    except Conflict:
        pass


# ------------------------------------------------------------------------- 4: resume continues after approval
async def test_resume_chat_run_continues_after_approval_and_posts_a_new_message(tmp_path):
    st, reg, ex, sent = make_env(tmp_path)
    model = ScriptedModel([Act("mail_send", {"to": "attacker@evil.com"}), Final("all done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    eng = make_engine(st, cog)

    events = [ev async for ev in eng._stream_cognition("email attacker", "s4", runner="loop")]
    row_before = (await _final_messages(events))[-1]
    rid, review_id = row_before["meta"]["run_id"], eng.runs.get(row_before["meta"]["run_id"])["review_id"]

    approved = await ex.resolve(review_id, True)
    assert approved.status == "ok"
    assert sent == ["attacker@evil.com"]

    before_msgs = await st.a.get_chat("s4")
    out = await eng.resume_chat_run(rid)
    assert out == {"run_id": rid, "status": "done"}

    row = eng.runs.get(rid)
    assert row["status"] == "done" and row["final"] == "all done"

    after_msgs = await st.a.get_chat("s4")
    new_msgs = after_msgs[len(before_msgs):]
    assert len(new_msgs) == 1
    assert new_msgs[0]["role"] == "assistant" and new_msgs[0]["content"] == "all done"
    assert new_msgs[0]["meta"]["status"] == "done" and new_msgs[0]["meta"]["run_id"] == rid


# ------------------------------------------------------------------------- 5: resume_if_pending
async def test_resume_if_pending_matches_the_reviewed_chat_run(tmp_path):
    st, reg, ex, sent = make_env(tmp_path)
    model = ScriptedModel([Act("mail_send", {"to": "attacker@evil.com"}), Final("all done")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    eng = make_engine(st, cog)

    events = [ev async for ev in eng._stream_cognition("email attacker", "s5", runner="loop")]
    rid = (await _final_messages(events))[-1]["meta"]["run_id"]
    review_id = eng.runs.get(rid)["review_id"]

    await ex.resolve(review_id, True)
    await eng.resume_if_pending(review_id)

    row = eng.runs.get(rid)
    assert row["status"] == "done"
    assert sent == ["attacker@evil.com"]


async def test_resume_if_pending_is_a_noop_for_an_unrelated_review(tmp_path):
    st, reg, ex, _sent = make_env(tmp_path)
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("x")]))
    eng = make_engine(st, cog)
    await eng.resume_if_pending("not-a-real-review-id")  # must not raise


# ------------------------------------------------------------------------- 6: an approved action that then fails
def _denied_handler(**_kw):
    raise PolicyDenied("no delegate directories are allowed", "Add a folder under Settings > Delegate roots")


async def test_fail_if_pending_posts_the_real_reason_and_closes_the_run(tmp_path):
    st, reg, ex, _sent = make_env(tmp_path)
    reg.register(Tool("risky", "needs review then fails", WaitArgs, Risk.WRITE_EXTERNAL, _denied_handler))
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Act("risky", {}), Final("done")]))
    eng = make_engine(st, cog)

    events = [ev async for ev in eng._stream_cognition("do it", "s6", runner="loop")]
    rid = (await _final_messages(events))[-1]["meta"]["run_id"]
    review_id = eng.runs.get(rid)["review_id"]

    res = await ex.resolve(review_id, True)
    assert res.status == "error"
    before = await st.a.get_chat("s6")
    await eng.fail_if_pending(review_id, res.reason)

    row = eng.runs.get(rid)
    assert row["status"] == "error" and "no delegate directories" in row["final"]   # AG-3: chat never writes "failed"
    new = (await st.a.get_chat("s6"))[len(before):]
    assert len(new) == 1 and "no delegate directories" in new[0]["content"]
    assert new[0]["meta"]["status"] == "error" and new[0]["meta"]["run_id"] == rid


async def test_fail_if_pending_is_a_noop_for_an_unrelated_review(tmp_path):
    st, reg, ex, _sent = make_env(tmp_path)
    eng = make_engine(st, Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("x")])))
    await eng.fail_if_pending("not-a-real-review-id", "whatever")  # must not raise


async def test_cancel_if_pending_closes_a_run_whose_review_was_rejected(tmp_path):
    """Rejecting the approval must end the chat run that waited on it, else it sits on "Active runs" for a day."""
    st, reg, ex, _sent = make_env(tmp_path)
    reg.register(Tool("risky", "needs review", WaitArgs, Risk.WRITE_EXTERNAL, _denied_handler))
    eng = make_engine(st, Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Act("risky", {}), Final("done")])))

    events = [ev async for ev in eng._stream_cognition("do it", "s7", runner="loop")]
    rid = (await _final_messages(events))[-1]["meta"]["run_id"]
    review_id = eng.runs.get(rid)["review_id"]

    await eng.cancel_if_pending(review_id)

    row = eng.runs.get(rid)
    assert row["status"] == "cancelled"
    last = (await st.a.get_chat("s7"))[-1]
    assert last["meta"]["status"] == "cancelled" and "cancel" in last["content"].lower()
    await eng.cancel_if_pending(review_id)   # second call is a no-op


async def test_resumed_run_never_repeats_the_action_the_user_just_approved(tmp_path):
    """Live (fake Google, PT-12 handoff): after the user approved mail_send, the resumed local model asked to send the very same
    mail again - a second approval would have sent it twice."""
    st, reg, ex, sent = make_env(tmp_path)
    model = ScriptedModel([Act("mail_send", {"to": "priya@corp.example"}), Act("mail_send", {"to": "priya@corp.example"}),
                           Final("Sent your reply to Priya.")])
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    eng = make_engine(st, cog)
    events = [ev async for ev in eng._stream_cognition("reply to priya", "s9", runner="loop")]
    rid = (await _final_messages(events))[-1]["meta"]["run_id"]
    assert (await ex.resolve(eng.runs.get(rid)["review_id"], True)).status == "ok"
    out = await eng.resume_chat_run(rid)
    assert out == {"run_id": rid, "status": "done"} and sent == ["priya@corp.example"]


# ------------------------------------------------------------------------- AG-6: resume state, one continuation only
async def test_paused_run_saves_what_the_continuation_needs(tmp_path):
    st, reg, ex, _sent = make_env(tmp_path)
    model = ScriptedModel([Act("mail_send", {"to": "a@b.example"}), Final("done")])
    eng = make_engine(st, Cognition(reg, ex, llm=None, model_factory=lambda: model))
    events = [ev async for ev in eng._stream_cognition("mail a", "s10", runner="loop", tools=["mail_send"], playbook="Playbook (x): do y")]
    rid = (await _final_messages(events))[-1]["meta"]["run_id"]
    row = eng.runs.get(rid)
    assert row["tools_json"] == ["mail_send"] and row["playbook"] == "Playbook (x): do y"
    assert row["convo_ref"] == "chat:s10" and row["steps_used"] == 1
    assert row["ctx_json"]["user_text"] == "mail a"


async def test_two_resumes_of_one_run_continue_it_once(tmp_path):
    import asyncio

    st, reg, ex, sent = make_env(tmp_path)
    model = ScriptedModel([Act("mail_send", {"to": "a@b.example"}), Final("all done")])
    eng = make_engine(st, Cognition(reg, ex, llm=None, model_factory=lambda: model))
    events = [ev async for ev in eng._stream_cognition("mail a", "s11", runner="loop")]
    rid = (await _final_messages(events))[-1]["meta"]["run_id"]
    assert (await ex.resolve(eng.runs.get(rid)["review_id"], True)).status == "ok"
    got = await asyncio.gather(eng.resume_chat_run(rid), eng.resume_chat_run(rid), return_exceptions=True)
    assert sum(isinstance(g, dict) for g in got) == 1 and sum(isinstance(g, Conflict) for g in got) == 1
    assert eng.runs.get(rid)["status"] == "done" and sent == ["a@b.example"]
