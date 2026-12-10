"""PI-50: each chat message is read against the conversation before routing/planning (chat e8aecb8f522a)."""
import json

import pytest

from kai import freshness, ladder
from kai.chat import ChatEngine
from kai.store import Store
from kai.turn_intent import needs_context, understand

HIST = ("user: howrah to puri bus service\n"
        "assistant: There is no direct bus service from Howrah to Puri. Travel by train or flight.")


def _ask(reply, calls):
    async def ask(kind, prompt):
        calls.append((kind, prompt))
        return reply
    return ask


@pytest.mark.asyncio
async def test_first_message_needs_no_model_call():
    calls = []
    t = await understand(_ask("{}", calls), "howrah to puri bus service", "")
    assert t.query == "howrah to puri bus service" and not t.followup and calls == []


@pytest.mark.asyncio
async def test_self_contained_message_keeps_its_text():
    calls = []
    t = await understand(_ask("{}", calls), "explain how photosynthesis works in desert plants", HIST)
    assert t.query.startswith("explain how photosynthesis") and calls == []


@pytest.mark.asyncio
async def test_followup_is_rewritten_with_conversation():
    calls = []
    t = await understand(_ask(json.dumps({"query": "train service from Howrah to Puri"}), calls), "ok, then train service?", HIST)
    assert t.followup and t.rewritten and t.query == "train service from Howrah to Puri"
    assert calls[0][0] == "contextualize" and "howrah to puri bus service" in calls[0][1]


@pytest.mark.asyncio
async def test_bad_model_reply_falls_back_to_last_request():
    t = await understand(_ask("not json", []), "ok, then train service?", HIST)
    assert "train service" in t.query and "howrah to puri" in t.query.lower()


@pytest.mark.asyncio
async def test_copied_assistant_reply_is_rejected():
    copy = "There is no direct bus service from Howrah to Puri. Travel by train or flight."
    t = await understand(_ask(json.dumps({"query": copy}), []), "ok, then train service?", HIST)
    assert t.query != copy and "train service" in t.query


@pytest.mark.asyncio
async def test_model_down_never_raises():
    async def ask(kind, prompt):
        raise RuntimeError("down")
    t = await understand(ask, "and the fare?", HIST)
    assert "fare" in t.query


def test_needs_context_rules():
    assert needs_context("ok, then train service?", HIST)
    assert needs_context("what about that one", HIST)
    assert not needs_context("ok, then train service?", "")
    assert not needs_context("/search trains", HIST)


def test_travel_questions_need_fresh_data():
    assert freshness.classify("train service from Howrah to Puri") == freshness.RECENT
    assert freshness.classify("howrah to puri bus service") == freshness.RECENT
    assert freshness.classify("how do I train a model") == freshness.STABLE
    assert ladder.classify("howrah to puri bus service").time_sensitive


@pytest.mark.asyncio
async def test_replay_reported_chat_second_turn_plans_on_standalone_query(tmp_path):
    """The reported chat: turn 2 must reach the answer engine as a train question about Howrah-Puri, not the bare
    'ok, then train service?', and must not come back as the earlier bus reply."""
    st = Store(tmp_path / "t.db")
    sid = "s1"
    st.create_session(sid)
    seen = []

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if kind == "understand":   # PT-02: the thinker replaced the separate contextualize call
            latest = prompt.rsplit('Latest user message: "', 1)[1].rstrip('"')
            q = "train service from Howrah to Puri" if latest.startswith("ok, then") else latest
            return json.dumps({"query": q, "intent": "answer", "size": "direct", "live": False, "reason": "test"})
        return "x"

    eng = ChatEngine(st, llm, search=None, session=sid)

    async def fake_fallback(text, sid_, history, intent="chat", understood=None):
        seen.append((text, history))
        yield await eng._final(sid_, "text", f"answer for: {text}")
    eng._fallback_reply = fake_fallback

    await eng.handle("howrah to puri bus service", sid)
    out = await eng.handle("ok, then train service?", sid)
    assert seen[0][0] == "howrah to puri bus service"
    assert seen[1][0] == "train service from Howrah to Puri"
    assert "howrah to puri bus service" in seen[1][1]          # history still travels with the turn
    assert out[-1]["content"] == "answer for: train service from Howrah to Puri"
    msgs = st.get_chat(sid)
    assert [m["content"] for m in msgs if m["role"] == "user"] == ["howrah to puri bus service", "ok, then train service?"]
