"""PT-01 (TH-1): the first stage of the core thinking model - understand every plain message against the chat."""
import json

import pytest

from kai.understand import Understanding, think_about

HIST = ("user: howrah to puri bus service\n"
        "assistant: There is no direct bus service from Howrah to Puri. Travel by train or flight.")


def ask_with(reply, calls=None):
    async def ask(kind, prompt):
        if calls is not None:
            calls.append((kind, prompt))
        r = reply.pop(0) if isinstance(reply, list) else reply
        if isinstance(r, Exception):
            raise r
        return r
    return ask


def verdict(**kw):
    d = {"query": "train service from Howrah to Puri", "intent": "lookup", "size": "multi", "live": True, "reason": "route question"}
    d.update(kw)
    return json.dumps(d)


@pytest.mark.asyncio
async def test_follow_up_becomes_a_standalone_multi_step_live_question():
    calls = []
    u = await think_about(ask_with(verdict(), calls), "ok, then train service?", HIST)
    assert (u.query, u.intent, u.size, u.live, u.source) == ("train service from Howrah to Puri", "lookup", "multi", True, "model")
    assert u.rewritten and calls[0][0] == "understand" and "howrah to puri bus service" in calls[0][1]
    assert "ok, then train service?" in calls[0][1]


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["hi", "Thanks!", "ok", "good morning", "/browse open x", "ধন্যবাদ"])
async def test_trivial_messages_skip_the_model(text):
    calls = []
    u = await think_about(ask_with("{}", calls), text, HIST)
    assert calls == [] and u.source == "rule" and u.intent == "chitchat" and u.size == "direct" and u.query == text.strip()


@pytest.mark.asyncio
async def test_one_call_serves_the_first_message_too():
    calls = []
    u = await think_about(ask_with(verdict(query="train service from Kolkata to Puri"), calls), "kolkata to puri train service", "")
    assert len(calls) == 1 and u.multi


@pytest.mark.asyncio
async def test_safety_net_forces_a_plan_and_live_data_when_the_model_says_direct_and_stable():
    u = await think_about(ask_with(verdict(query="cheapest flights from Delhi to Goa", intent="answer", size="direct", live=False)),
                          "cheapest flights from delhi to goa", "")
    assert u.size == "multi" and u.live and "rules" in u.reason


@pytest.mark.asyncio
async def test_safety_net_does_not_touch_tasks_actions_or_chitchat():
    for intent in ("task", "action", "browse", "chitchat"):
        u = await think_about(ask_with(verdict(query="compare the best options to deploy this", intent=intent, size="direct", live=False)),
                              "compare the best options to deploy this", "")
        assert u.size == "direct" and u.intent == intent


@pytest.mark.asyncio
async def test_a_stable_fact_stays_direct():
    u = await think_about(ask_with(verdict(query="what is photosynthesis", intent="answer", size="direct", live=False, reason="stable fact")),
                          "what is photosynthesis", HIST)
    assert (u.size, u.live, u.intent) == ("direct", False, "answer")


@pytest.mark.asyncio
async def test_bad_json_is_retried_once_with_the_error_then_rules_take_over():
    calls = []
    u = await think_about(ask_with(["nope", verdict()], calls), "ok, then train service?", HIST)
    assert u.source == "model" and len(calls) == 2 and "rejected" in calls[1][1]
    calls2 = []
    u2 = await think_about(ask_with(["nope", "still nope"], calls2), "ok, then train service?", HIST)
    assert u2.source == "rules" and len(calls2) == 2 and "howrah to puri" in u2.query.lower() and "train service" in u2.query


@pytest.mark.asyncio
async def test_model_down_never_raises_and_rules_decide():
    u = await think_about(ask_with(RuntimeError("down")), "best phones under 20000", "")
    assert u.source == "rules" and u.multi   # the keyword gate still plans a list question
    assert u.query == "best phones under 20000"


@pytest.mark.asyncio
async def test_a_copied_assistant_reply_is_not_accepted_as_the_query():
    copy = "There is no direct bus service from Howrah to Puri. Travel by train or flight."
    u = await think_about(ask_with(verdict(query=copy, intent="answer", size="direct", live=False)), "ok, then train service?", HIST)
    assert u.query != copy and "train service" in u.query


@pytest.mark.asyncio
async def test_unknown_intent_and_size_are_normalised():
    u = await think_about(ask_with(verdict(intent="weird", size="huge")), "what about the second one", HIST)
    assert u.intent == "answer" and u.size in ("direct", "multi")


def test_line_and_meta_describe_the_decision():
    u = Understanding("train?", "train service from Howrah to Puri", "lookup", "multi", True, "route question")
    assert u.line() == "Understood: train service from Howrah to Puri (lookup, several steps, live data; route question)"
    assert u.as_meta()["size"] == "multi" and "text" not in u.as_meta()
