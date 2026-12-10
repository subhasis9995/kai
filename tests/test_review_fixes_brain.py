"""PRF-30..35 (S4, review 2026-11-30): turn correlation ids, journey cost, lesson ageing, feedback reflection, chat summary,
understanding confidence, graph frontier in SQL. Cheap tests: no model, no network."""
import datetime
import json

import pytest

from kai import log as klog
from kai._chat_answer import _ChatAnswerMixin
from kai.onebrain.brain import Brain
from kai.onebrain.journey import LESSON_MAX_AGE_DAYS, JourneyStore, _first_json_array
from kai.store import Store
from kai.turn_intent import summary_of
from kai.understand import think_about
from kai.usage import Ledger


# ------------------------------------------------------------------ AG-11: usage.cid, since(cid), cost_of
def test_ledger_tallies_one_turn_by_its_id_not_by_watermark(tmp_path):
    lg = Ledger(Store(tmp_path / "u.db"))
    lg.record("local", "m", "chat", 10, 5, cid="turn-a")
    lg.record("claude", "c", "agent_step", 100, 50, external=True, cost_usd=0.01, cid="turn-a")
    lg.record("local", "m", "dream", 999, 999, cid="job-b")   # a concurrent background call
    assert lg.since("turn-a") == {"ext_tokens": 150, "local_tokens": 15}
    c = lg.cost_of("turn-a")
    assert c["tier"] == "claude" and c["ext_tokens"] == 150 and c["cost_usd"] == 0.01
    assert lg.cost_of("nothing")["tier"] == ""
    m = lg.mark()                                             # the old int watermark still works
    lg.record("local", "m", "chat", 1, 1, cid="turn-c")
    assert lg.since(m) == {"ext_tokens": 0, "local_tokens": 2}


def test_ledger_record_reads_the_turn_context_variable(tmp_path):
    lg = Ledger(Store(tmp_path / "u.db"))
    token = klog.set_turn("turn-ctx")
    try:
        lg.record("local", "m", "chat", 3, 4)
    finally:
        klog.reset_turn(token)
    assert lg.since("turn-ctx")["local_tokens"] == 7 and klog.get_turn() == ""


def test_journey_finish_records_tier_tokens_cost_and_keeps_the_highest_tier(tmp_path):
    js = JourneyStore(Store(tmp_path / "j.db"))
    jid = js.start(origin="chat", query="q", shape="loop")
    js.finish(jid, "review", tier="claude", tokens=100, cost_usd=0.02, cid="turn-1")
    js.finish(jid, "done", tier="local", tokens=10, local_tokens=40, cost_usd=0.001)   # the resumed part
    j = js.get(jid)
    assert j["tier"] == "claude" and j["tokens"] == 110 and j["local_tokens"] == 40 and j["outcome"] == "done"
    assert abs(j["cost_usd"] - 0.021) < 1e-9 and j["cid"] == "turn-1"


# ------------------------------------------------------------------ AG-15: lessons age out / retire; feedback reflects
def _clock(day):
    return lambda: datetime.datetime(2026, 11, day, 12, tzinfo=datetime.UTC)


def test_a_lesson_followed_by_bad_runs_is_retired(tmp_path):
    st = Store(tmp_path / "j.db")
    js = JourneyStore(st, clock=_clock(1))
    jid = js.start(origin="chat", query="q", shape="loop", capabilities=["web_search"])
    js.finish(jid, "failed")
    js._save_lessons(jid, [{"capability": "web_search", "advice": "add the year", "ts": _clock(1)().isoformat()}])
    assert js.lessons() == {"web_search": ["add the year"]}
    for _ in range(3):
        j = js.start(origin="chat", query="q", shape="loop", capabilities=["web_search"])
        js.finish(j, "failed")
    stats = js.lesson_stats()
    assert stats[0]["misses"] == 3 and stats[0]["hits"] == 0 and stats[0]["live"] is False
    assert js.lessons() == {}


def test_an_old_lesson_expires(tmp_path):
    st = Store(tmp_path / "j.db")
    js = JourneyStore(st, clock=_clock(1))
    jid = js.start(origin="chat", query="q", shape="loop", capabilities=["mail_search"])
    old = (_clock(1)() - datetime.timedelta(days=LESSON_MAX_AGE_DAYS + 1)).isoformat()
    js._save_lessons(jid, [{"capability": "mail_search", "advice": "search the sender", "ts": old}])
    assert js.lessons() == {}


def test_find_maps_feedback_targets_to_journeys(tmp_path):
    js = JourneyStore(Store(tmp_path / "j.db"))
    a = js.start(origin="chat", query="q", shape="loop")
    js.finish(a, "done", message_id=42, run_id="r1")
    assert js.find("answer", "42") == a and js.find("run", "r1") == a
    assert js.find("answer", "7") is None and js.find("card", "x") is None


@pytest.mark.asyncio
async def test_a_thumbs_down_after_the_fact_writes_a_lesson(tmp_path):
    st = Store(tmp_path / "j.db")
    from kai.feedback import FeedbackStore
    fb = FeedbackStore(st)
    js = JourneyStore(st)
    asked = []

    async def llm(kind, prompt):
        asked.append(kind)
        return 'Here: [{"capability": "web_search", "advice": "check the date of the page"}] done'

    b = Brain(llm, journeys=js)
    jid = js.start(origin="chat", query="price of x", shape="loop", capabilities=["web_search"])
    js.finish(jid, "done", message_id=9)
    fb.add("answer", "9", "wrong", "old price")
    await b.on_feedback("answer", "9", "wrong")
    for t in list(b._bg):
        await t
    assert "reflect_journey" in asked
    assert js.lessons() == {"web_search": ["check the date of the page"]}


def test_first_json_array_skips_prose_brackets():
    assert _first_json_array('see [note] then [{"capability": "a", "advice": "b"}]') == [{"capability": "a", "advice": "b"}]
    assert _first_json_array('{"lessons": [{"capability": "a", "advice": "b"}]}') == [{"capability": "a", "advice": "b"}]
    assert _first_json_array("nothing here") == []


# ------------------------------------------------------------------ AG-5: summary survives
HIST = ("Earlier in this chat (summary): the user is planning a Puri trip in December and asked for buses.\n"
        "user: howrah to puri bus service\nassistant: no direct bus")


def test_summary_of_reads_the_rolling_summary():
    assert summary_of(HIST).startswith("the user is planning a Puri trip")
    assert summary_of("user: hi\nassistant: hello") == ""


def test_convo_block_keeps_the_summary_and_the_newest_turns():
    turns = "\n".join(f"user: question {i} " + "x" * 200 + f"\nassistant: answer {i}" for i in range(40))
    conv = "Earlier in this chat (summary): the original request was a Puri trip.\n" + turns
    block = _ChatAnswerMixin._convo_block(conv, limit=3000)
    assert block.startswith("Earlier in this chat (summary): the original request")
    assert "answer 39" in block and "question 0 " not in block and len(block) <= 3000
    assert _ChatAnswerMixin._convo_block("user: short") == "user: short"


@pytest.mark.asyncio
async def test_think_about_sees_the_summary():
    seen = []

    async def ask(kind, prompt):
        seen.append(prompt)
        return json.dumps({"query": "train from Howrah to Puri", "intent": "lookup", "size": "multi", "live": True, "reason": "r"})

    await think_about(ask, "and trains?", HIST)
    assert "Earlier in this chat: the user is planning a Puri trip" in seen[0]


# ------------------------------------------------------------------ AG-20: low confidence on a follow-up -> one H1 reading
@pytest.mark.asyncio
async def test_unsure_follow_up_is_read_again_by_h1_once():
    h1 = []

    async def ask(kind, prompt):
        return json.dumps({"query": "trains?", "intent": "answer", "size": "direct", "live": False, "reason": "r", "confidence": 0.3})

    async def escalate(kind, prompt):
        h1.append(kind)
        return json.dumps({"query": "train service from Howrah to Puri", "intent": "lookup", "size": "multi", "live": True,
                           "reason": "route", "confidence": 0.9})

    u = await think_about(ask, "and trains?", HIST, escalate=escalate)
    assert h1 == ["understand"] and u.query == "train service from Howrah to Puri" and "H1" in u.reason


@pytest.mark.asyncio
async def test_confident_or_standalone_messages_never_escalate():
    async def ask(kind, prompt):
        return json.dumps({"query": "what is photosynthesis", "intent": "answer", "size": "direct", "live": False, "reason": "r",
                           "confidence": 0.95})

    async def escalate(kind, prompt):
        raise AssertionError("must not escalate")

    u = await think_about(ask, "what is photosynthesis", HIST, escalate=escalate)
    assert u.confidence == 0.95


@pytest.mark.asyncio
async def test_a_failed_h1_reading_keeps_the_local_verdict():
    from kai.errors import BudgetStop

    async def ask(kind, prompt):
        return json.dumps({"query": "trains to puri", "intent": "lookup", "size": "direct", "live": True, "reason": "r", "confidence": 0.2})

    async def escalate(kind, prompt):
        raise BudgetStop("cap reached")

    u = await think_about(ask, "and trains?", HIST, escalate=escalate)
    assert u.query == "trains to puri"


# ------------------------------------------------------------------ AG-1: chat hands the loop pinned lines + step history
@pytest.mark.asyncio
async def test_chat_pins_conversation_and_playbook_and_passes_steps_as_history(tmp_path):
    from kai.chat import ChatEngine
    from kai.taint import TaintTracker
    seen = {}

    class Spy:
        async def stream(self, goal, tracker=None, runner="loop", history=None, pinned=None, **kw):
            seen.update(history=history, pinned=pinned)
            yield {"type": "final", "text": "ok"}

    eng = ChatEngine(Store(tmp_path / "c.db"), None, None, cognition=Spy())
    hist = ["ACTION web_search {}", "RESULT page"]
    evs = [e async for e in eng._drive_cognition("g", TaintTracker(), "loop", hist, conv_history="user: hi\nassistant: hello",
                                                  playbook="Playbook (x): y")]
    assert evs[-1]["type"] == "_done"
    assert seen["history"] == hist
    assert seen["pinned"][0].startswith("user: Earlier conversation") and seen["pinned"][1] == "user: Playbook (x): y"
