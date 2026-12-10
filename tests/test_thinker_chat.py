"""PT-02/03/07 (TH-2, TH-3, TH-6): every plain message goes through understanding; the verdict routes it and is traceable."""
import json
from types import SimpleNamespace

import pytest
from tests.test_chat_runs import make_env

from kai.agent_loop import Final, ScriptedModel
from kai.chat import ChatEngine
from kai.chat_cards import CardCommands
from kai.cognition import Cognition


def verdict(**kw):
    d = {"query": "x", "intent": "answer", "size": "direct", "live": False, "reason": "t"}
    d.update(kw)
    return json.dumps(d)


class Decomposer:
    """Records what it is asked; plans nothing (so we only test routing)."""
    def __init__(self, noplan=False):
        self.calls, self.noplan = [], noplan

    async def stream(self, question, context="", tracker=None, should_stop=None, **_kw):   # PRF-51 adds tools=, run_id=
        self.calls.append(question)
        if self.noplan:
            yield {"type": "noplan"}
            return
        from kai import planner as P
        tree = P.parse_tree(json.dumps({"nodes": [{"id": "a", "question": "q1", "kind": "lookup"}, {"id": "b", "question": "merge", "kind": "compare", "depends_on": ["a"]}]}), question)
        for n in tree.nodes:
            n.status, n.finding = P.DONE, "found"
        yield {"type": "plan", "tree": tree}
        yield {"type": "answer", "text": "planned answer for " + question, "tree": tree}


def engine(tmp_path, understand_reply, *, decomposer=None, brain_text="direct brain answer", seen_live=None):
    st, reg, ex, _ = make_env(tmp_path)
    st.create_session("s1")
    calls = []

    async def llm(kind, prompt):
        calls.append((kind, prompt))
        if kind == "understand":
            return understand_reply(prompt) if callable(understand_reply) else understand_reply
        if kind == "route":
            return json.dumps({"intent": "chat"})
        return "Generic response"
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final(brain_text)]))
    if seen_live is not None:
        orig = cog.stream

        def spy(goal, *a, **kw):
            seen_live.append(kw.get("live", False))
            return orig(goal, *a, **kw)
        cog.stream = spy
    eng = ChatEngine(st, llm, None, session="s1", cognition=cog)
    eng.card_commands = CardCommands(SimpleNamespace(registry=reg, executor=ex))
    eng.decomposer = decomposer
    return eng, st, calls


@pytest.mark.asyncio
async def test_multi_step_verdict_goes_to_the_planner_with_the_standalone_question(tmp_path):
    d = Decomposer()
    eng, st, calls = engine(tmp_path, verdict(query="train service from Howrah to Puri", intent="lookup", size="multi", live=True), decomposer=d)
    out = await eng.handle("ok, then train service?", "s1")
    assert d.calls == ["train service from Howrah to Puri"]
    assert out[-1]["content"] == "planned answer for train service from Howrah to Puri"
    meta = out[-1]["meta"]
    assert meta["understood"]["size"] == "multi" and meta["steps"][0].startswith("Understood: train service from Howrah to Puri (lookup, several steps, live data")
    assert [c[0] for c in calls].count("route") == 0           # one understanding call replaced the separate router call
    assert [m["content"] for m in st.get_chat("s1") if m["role"] == "user"] == ["ok, then train service?"]   # the user's own words are stored


@pytest.mark.asyncio
async def test_direct_verdict_skips_the_planner_and_carries_the_live_hint(tmp_path):
    d, live = Decomposer(), []
    eng, _, _ = engine(tmp_path, verdict(query="what is photosynthesis", size="direct", live=False), decomposer=d, seen_live=live)
    out = await eng.handle("what is photosynthesis", "s1")
    assert d.calls == [] and out[-1]["meta"]["agent"] == "cognition" and out[-1]["meta"]["understood"]["size"] == "direct"
    assert live == [False]
    live2, d2 = [], Decomposer()
    eng2, _, _ = engine(tmp_path / "b", verdict(query="usd to inr", intent="lookup", size="direct", live=True), decomposer=d2, seen_live=live2)
    await eng2.handle("usd to inr", "s1")
    assert live2 == [True]                                       # TH-3: the brain's fetch-first guard is told current data is needed


@pytest.mark.asyncio
async def test_planner_giving_up_falls_back_to_the_ordinary_brain(tmp_path):
    eng, _, _ = engine(tmp_path, verdict(query="compare iphone and pixel", intent="lookup", size="multi", live=True), decomposer=Decomposer(noplan=True))
    out = await eng.handle("compare iphone and pixel", "s1")
    assert out[-1]["meta"]["agent"] == "cognition"


@pytest.mark.asyncio
async def test_task_verdict_proposes_a_task_with_the_standalone_text(tmp_path):
    eng, st, _ = engine(tmp_path, verdict(query="add dark mode to my app", intent="task", size="direct"), decomposer=Decomposer())
    out = await eng.handle("please add dark mode to my app", "s1")
    assert out[-1]["kind"] in ("proposal", "text") and "dark mode" in out[-1]["content"].lower()


@pytest.mark.asyncio
async def test_greeting_costs_no_understanding_call(tmp_path):
    eng, _, calls = engine(tmp_path, verdict(), decomposer=Decomposer())
    await eng.handle("hi", "s1")
    assert [c for c in calls if c[0] in ("understand", "route")] == []


@pytest.mark.asyncio
async def test_model_down_falls_back_to_rules_and_the_legacy_router(tmp_path):
    d = Decomposer()
    eng, _, calls = engine(tmp_path, "not json", decomposer=d)
    out = await eng.handle("best phones under 20000", "s1")
    assert d.calls == ["best phones under 20000"]                # the keyword gate still plans a list question
    assert out[-1]["meta"]["understood"]["source"] == "rules"
    assert any(c[0] == "route" for c in calls)


@pytest.mark.asyncio
async def test_think_command_plans_when_it_can_and_uses_the_brain_when_it_cannot(tmp_path):
    d = Decomposer()
    eng, _, _ = engine(tmp_path, verdict(), decomposer=d)
    out = await eng.handle("/think should I learn rust or go", "s1")
    assert d.calls == ["should I learn rust or go"] and out[-1]["content"].startswith("planned answer")
    eng2, _, _ = engine(tmp_path / "b", verdict(), decomposer=Decomposer(noplan=True))
    ran = []
    kw_seen = {}

    async def brain(text, sid, **kw):
        ran.append(text)
        kw_seen.update(kw)
        yield await eng2._final(sid, "text", "direct brain answer")
    eng2._stream_cognition = brain
    out2 = await eng2.handle("/think should I learn rust or go", "s1")
    assert ran == ["should I learn rust or go"] and out2[-1]["content"] == "direct brain answer"
    assert kw_seen.get("runner") == "loop"
    assert kw_seen.get("start_tier") == 1


@pytest.mark.asyncio
async def test_small_talk_gets_a_plain_reply_not_the_tool_brain(tmp_path):
    """Live run: 'hi' ran the whole tool-calling brain (5.8 k local tokens)."""
    spy = []
    eng, _, calls = engine(tmp_path, verdict(query="hello there my friend", intent="chitchat", size="direct"), decomposer=Decomposer(), seen_live=spy)
    out = await eng.handle("hello there my friend", "s1")
    assert spy == [] and out[-1]["content"] == "Generic response"     # `chat` kind reply, Cognition never ran
    assert out[-1]["meta"]["understood"]["intent"] == "chitchat"


@pytest.mark.asyncio
async def test_stable_general_question_uses_the_answer_ladder_not_the_tool_brain(tmp_path):
    """Live run: 'what is photosynthesis' spent 18 k local + 20 k Claude tokens in the tool-calling brain."""
    spy = []
    eng, _, _ = engine(tmp_path, verdict(query="what is photosynthesis", intent="answer", size="direct", live=False), decomposer=Decomposer(), seen_live=spy)
    ran = []
    eng.ladder = object()

    async def ladder(text, sid, history, **kw):
        ran.append(text)
        yield await eng._final(sid, "text", "ladder answer")
    eng._ladder = ladder
    out = await eng.handle("what is photosynthesis", "s1")
    assert ran == ["what is photosynthesis"] and spy == [] and out[-1]["content"] == "ladder answer"
    eng2, _, _ = engine(tmp_path / "b", verdict(query="usd to inr", intent="answer", size="direct", live=True), decomposer=Decomposer())
    eng2.ladder = object()
    eng2._ladder = ladder
    ran.clear()
    out2 = await eng2.handle("usd to inr", "s1")
    assert ran == [] and out2[-1]["meta"]["agent"] == "cognition"     # live data still goes to the brain (fetch-first guard)


class _FakeLadder:
    async def run(self, text, history, force_web=False, ref=None):
        yield {"type": "status", "text": "Thinking..."}
        yield {"type": "answer", "answer": SimpleNamespace(text="Photosynthesis turns light into sugar.", tier="local", sources=[],
                                                           steps=["Answered from the local model"], notes=[], ext_tokens=0, local_tokens=40)}


@pytest.mark.asyncio
async def test_ladder_and_plain_replies_carry_the_understood_line(tmp_path):
    """PT-11c: only brain and planned answers showed what was understood; ladder and plain replies showed nothing."""
    eng, _, _ = engine(tmp_path, verdict(query="what is photosynthesis", intent="answer", size="direct", live=False), decomposer=Decomposer())
    eng.ladder = _FakeLadder()
    meta = (await eng.handle("what is photosynthesis", "s1"))[-1]["meta"]
    assert meta["understood"]["query"] == "what is photosynthesis"
    assert meta["steps"][0].startswith("Understood: what is photosynthesis (answer, one step, stable")
    assert meta["steps"][1] == "Answered from the local model"
    eng2, _, _ = engine(tmp_path / "b", verdict(query="hello there my friend", intent="chitchat", size="direct"), decomposer=Decomposer())
    meta2 = (await eng2.handle("hello there my friend", "s1"))[-1]["meta"]
    assert meta2["steps"] == [meta2["steps"][0]] and meta2["steps"][0].startswith("Understood: hello there my friend (chitchat")


@pytest.mark.asyncio
async def test_brain_falling_back_to_the_ladder_keeps_the_understood_line(tmp_path):
    eng, _, _ = engine(tmp_path, verdict(query="usd to inr", intent="answer", size="direct", live=True), decomposer=Decomposer())
    eng.ladder = _FakeLadder()

    async def broken(*a, **kw):
        yield {"type": "_done", "text": "", "error": True, "steps": [], "freshness": None}
    eng._drive_cognition = broken
    meta = (await eng.handle("usd to inr", "s1"))[-1]["meta"]
    assert meta["understood"]["live"] is True and meta["steps"][0].startswith("Understood: usd to inr")


class _ActionDecomposer(Decomposer):
    async def stream(self, question, context="", tracker=None, should_stop=None, **_kw):   # PRF-51 adds tools=, run_id=
        from kai import planner as P
        tree = P.parse_tree(json.dumps({"nodes": [{"id": "a", "question": "latest HDFC mail", "kind": "lookup"},
                                                  {"id": "b", "question": "merge", "kind": "compare", "depends_on": ["a"]}],
                                        "then": "Reply to the HDFC mail: I will pay by Friday."}), question)
        for n in tree.nodes:
            n.status, n.finding = P.DONE, "found"
        yield {"type": "plan", "tree": tree}
        yield {"type": "answer", "text": "The HDFC mail (bank@hdfc.example) says your card bill is due.", "tree": tree}


@pytest.mark.asyncio
async def test_plan_ending_in_an_action_hands_it_to_the_loop_which_asks_for_approval(tmp_path):
    """PT-12 (ADR-014 #3): the plan only reads; the write goes through the executor and waits for the user's approval."""
    from kai.agent_loop import Act
    st, reg, ex, sent = make_env(tmp_path)
    st.create_session("s1")
    model = ScriptedModel([Act("mail_send", {"to": "bank@hdfc.example"}), Final("sent")])
    goals, trackers = [], []
    cog = Cognition(reg, ex, llm=None, model_factory=lambda: model)
    orig = cog.stream

    def spy(goal, *a, **kw):
        goals.append(goal)
        trackers.append(kw.get("tracker"))
        assert kw.get("require_tool") is True       # an action must be done with a tool, not answered in words
        return orig(goal, *a, **kw)
    cog.stream = spy

    async def llm(kind, prompt):
        return verdict(query="reply to the hdfc mail that I will pay by friday", intent="action", size="multi", live=False) if kind == "understand" else "x"
    eng = ChatEngine(st, llm, None, session="s1", cognition=cog)
    eng.card_commands = CardCommands(SimpleNamespace(registry=reg, executor=ex))
    eng.decomposer = _ActionDecomposer()
    out = await eng.handle("reply to the hdfc mail that I will pay by friday", "s1")
    finals = [m for m in out if m.get("role") == "assistant"]
    assert finals[0]["content"].startswith("The HDFC mail")
    assert any(s.startswith("→ Then: Reply to the HDFC mail") for s in finals[0]["meta"]["steps"])
    assert len(goals) == 1 and "with your tools" in goals[0] and "Reply to the HDFC mail: I will pay by Friday." in goals[0]
    assert "bank@hdfc.example" not in goals[0]                                 # the action is the trusted goal, findings are not
    assert trackers[0] is not None and trackers[0].tainted                    # plan findings came from outside: the run is tainted
    seen = model.seen[0]
    assert any("<<<UNTRUSTED source=plan" in h and "bank@hdfc.example" in h for h in seen)
    assert finals[-1]["meta"]["status"] == "awaiting_review" and finals[-1]["meta"]["review_id"]
    assert sent == []                                                          # nothing was sent before approval
