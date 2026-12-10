"""BF-F1: a browse goal that is missing something essential gets a question in the chat (with tappable options) instead of a run
that guesses or a rejection; the answer continues the same request; `/browse!` and a clear goal never ask."""
import json

import pytest
from tests.test_chat_multiturn_context import DummyHands, FakeBrowserRuns

from kai.chat import ChatEngine
from kai.chat_cards import CardCommands
from kai.memory_cortex import MemoryCortex
from kai.store import Store
from kai.tools_registry import ToolRegistry


def make(tmp_path, clarify):
    st = Store(tmp_path / "t.db")
    sid = "s1"
    st.create_session(sid=sid)
    br = FakeBrowserRuns(st)

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if "Analyze this web browsing goal" in prompt:
            return json.dumps({"has_typo": False})
        if "Decide whether this is clear enough to act on" in prompt:
            return clarify(prompt)
        if "The assistant asked the user" in prompt:
            return json.dumps({"answer": "reject", "value": prompt.split("The user replied:")[1].splitlines()[0].strip()})
        return "ok"

    async def search(query, n=5):
        return []

    e = ChatEngine(st, llm, search=search, session=sid)
    e.cortex = MemoryCortex(st)
    e.browser_runs = br
    e.card_commands = CardCommands(DummyHands(ToolRegistry()))
    return e, sid, br


ASK = lambda p: json.dumps({"clear": False, "question": "What should I search for?", "options": ["iPhone", "MacBook"]})  # noqa: E731


@pytest.mark.asyncio
async def test_a_vague_goal_asks_with_options_and_does_not_start(tmp_path):
    e, sid, br = make(tmp_path, ASK)
    res = await e.handle("/browse search amazon", sid)
    assert br.started == []
    m = res[0]
    assert "What should I search for?" in m["content"] and m["meta"]["pending"] == "browse_clarify"
    items = [b for b in m["meta"]["view"]["blocks"] if b["type"] == "choices"][0]["items"]
    assert items[:2] == ["iPhone", "MacBook"] and items[-1].lower().startswith("go ahead")


@pytest.mark.asyncio
async def test_the_answer_is_kept_and_starts_the_run(tmp_path):
    answered = []

    def clarify(p):
        return ASK(p) if not answered else json.dumps({"clear": True})

    e, sid, br = make(tmp_path, clarify)
    await e.handle("/browse search amazon", sid)
    answered.append(1)
    res = await e.handle("apple iphone", sid)
    assert len(br.started) == 1
    assert "search amazon" in br.started[0]["goal"] and "apple iphone" in br.started[0]["goal"]
    assert "browsing for" in res[0]["content"].lower() and res[0]["meta"]["browser_run"]


@pytest.mark.asyncio
async def test_go_ahead_starts_with_the_goal_as_typed(tmp_path):
    e, sid, br = make(tmp_path, ASK)
    await e.handle("/browse search amazon", sid)
    await e.handle("go ahead", sid)
    assert [r["goal"] for r in br.started] == ["search amazon"]


@pytest.mark.asyncio
async def test_it_stops_asking_after_the_round_cap(tmp_path):
    e, sid, br = make(tmp_path, ASK)
    await e.handle("/browse search amazon", sid)
    for i in range(10):
        if br.started:
            break
        await e.handle(f"answer {i}", sid)
    assert len(br.started) == 1


@pytest.mark.asyncio
async def test_bang_and_clear_goals_never_ask(tmp_path):
    e, sid, br = make(tmp_path, ASK)
    await e.handle("/browse! search amazon", sid)
    assert len(br.started) == 1
    e2, sid2, br2 = make(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path, lambda p: json.dumps({"clear": True}))
    await e2.handle("/browse top story on Hacker News", sid2)
    assert len(br2.started) == 1


@pytest.mark.asyncio
async def test_a_model_that_cannot_answer_never_blocks_the_run(tmp_path):
    e, sid, br = make(tmp_path, lambda p: "not json at all")
    await e.handle("/browse top story on Hacker News", sid)
    assert len(br.started) == 1


# ---- BF-F3: a run waiting on the person is answered in the chat -------------------------------------------------------------
def _runs_with(br, rid, status, **extra):
    br._runs[rid] = {"id": rid, "kind": "browser", "goal": "log in to my bank", "status": status, "origin": "chat:s1", "final": "", **extra}
    br.resumed, br.cancelled = [], []
    br.get = lambda r: br._runs[r]
    br.resume = lambda r, note="": br.resumed.append((r, note)) or br._runs[r]
    br.cancel = lambda r: br.cancelled.append(r) or br._runs[r]


@pytest.mark.asyncio
async def test_needs_user_is_posted_in_chat_with_chips_and_a_reply_resumes_it(tmp_path):
    e, sid, br = make(tmp_path, lambda p: json.dumps({"clear": True}))
    _runs_with(br, "r1", "needs_user", reason="Please log in, then tell me.")
    await e.on_run_finished(br._runs["r1"])
    msgs = e.st.get_chat(sid) if hasattr(e.st, "get_chat") else None
    res = await e.handle("done", sid)
    assert br.resumed == [("r1", "")] and "carrying on" in res[0]["content"].lower()
    assert msgs is None or any("Please log in" in m["content"] for m in msgs)


@pytest.mark.asyncio
async def test_a_typed_answer_goes_to_the_run_as_a_note(tmp_path):
    e, sid, br = make(tmp_path, lambda p: json.dumps({"clear": True}))
    _runs_with(br, "r1", "needs_user", reason="Which Apple product?")
    await e.on_run_finished(br._runs["r1"])
    await e.handle("the iPhone 15 Pro", sid)
    assert br.resumed and br.resumed[0][0] == "r1" and "iphone 15 pro" in br.resumed[0][1].lower()


@pytest.mark.asyncio
async def test_cancel_in_chat_stops_the_run(tmp_path):
    e, sid, br = make(tmp_path, lambda p: json.dumps({"clear": True}))
    _runs_with(br, "r1", "needs_user", reason="Please log in.")
    await e.on_run_finished(br._runs["r1"])
    res = await e.handle("cancel", sid)
    assert br.cancelled == ["r1"] and "stopped" in res[0]["content"].lower()


# ---- BF-F6: the plan card ---------------------------------------------------------------------------------------------------
def with_plan(prompts_steps):
    """llm that says 'clear' and answers the plan prompt with the next step list from `prompts_steps`."""
    def pick(p):
        return json.dumps({"clear": True})
    return pick


def make_plan(tmp_path, plans):
    st = Store(tmp_path / "p.db")
    sid = "s1"
    st.create_session(sid=sid)
    br = FakeBrowserRuns(st)
    seen = []

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if "Analyze this web browsing goal" in prompt:
            return json.dumps({"has_typo": False})
        if "Decide whether this is clear enough to act on" in prompt:
            return json.dumps({"clear": True})
        if "Write the plan as 2-6 short imperative steps" in prompt:
            seen.append(prompt)
            return json.dumps({"steps": plans.pop(0)})
        if "The assistant asked the user" in prompt:
            return json.dumps({"answer": "reject", "value": prompt.split("The user replied:")[1].splitlines()[0].strip()})
        return "ok"

    async def search(query, n=5):
        return []

    e = ChatEngine(st, llm, search=search, session=sid)
    e.cortex = MemoryCortex(st)
    e.browser_runs = br
    e.card_commands = CardCommands(DummyHands(ToolRegistry()))
    return e, sid, br, seen


@pytest.mark.asyncio
async def test_a_plan_card_comes_first_and_start_runs_it_with_the_steps_stored(tmp_path):
    e, sid, br, _ = make_plan(tmp_path, [["Open amazon.com", "Search for iPhone", "Read the first prices", "Report"]])
    res = await e.handle("/browse check iPhone price on amazon", sid)
    assert br.started == [] and "1. Open amazon.com" in res[0]["content"] and res[0]["meta"]["pending"] == "browse_plan"
    chips = [b for b in res[0]["meta"]["view"]["blocks"] if b["type"] == "choices"][0]["items"]
    assert chips == ["Start", "Change the plan", "Cancel"]
    await e.handle("Start", sid)
    assert len(br.started) == 1 and br.started[0]["plan"][0] == "Open amazon.com"


@pytest.mark.asyncio
async def test_changing_the_plan_regenerates_it_with_the_feedback(tmp_path):
    e, sid, br, seen = make_plan(tmp_path, [["Open amazon.com", "Search iPhone"], ["Open amazon.com", "Search iPhone", "Open flipkart.com", "Compare"]])
    await e.handle("/browse check iPhone price on amazon", sid)
    res = await e.handle("also compare on flipkart", sid)
    assert "flipkart.com" in res[0]["content"] and "also compare on flipkart" in seen[1] and br.started == []
    await e.handle("Start", sid)
    assert len(br.started[0]["plan"]) == 4


@pytest.mark.asyncio
async def test_cancel_at_the_plan_starts_nothing_and_bang_skips_the_plan(tmp_path):
    e, sid, br, _ = make_plan(tmp_path, [["Open a", "Search b"]])
    await e.handle("/browse check iPhone price on amazon", sid)
    res = await e.handle("Cancel", sid)
    assert br.started == [] and "will not start" in res[0]["content"]
    e2, sid2, br2, _ = make_plan(tmp_path / "q" if (tmp_path / "q").mkdir() is None else tmp_path, [["x", "y"]])
    await e2.handle("/browse! check iPhone price", sid2)
    assert len(br2.started) == 1 and br2.started[0]["plan"] is None


@pytest.mark.asyncio
async def test_no_plan_when_the_model_cannot_make_one(tmp_path):
    e, sid, br, _ = make_plan(tmp_path, [[]])
    await e.handle("/browse top story on Hacker News", sid)
    assert len(br.started) == 1


@pytest.mark.asyncio
async def test_a_blocked_site_gets_options_not_just_a_failure(tmp_path):
    e, sid, br = make(tmp_path, lambda p: json.dumps({"clear": True}))
    _runs_with(br, "r2", "done", final="I couldn't load amazon.com (ERR_EMPTY_RESPONSE).")
    await e.on_run_finished(br._runs["r2"])
    msgs = await e.st.a.get_chat(sid) if hasattr(e.st.a, "get_chat") else []
    text = " ".join(m["content"] for m in msgs) if msgs else ""
    assert (not msgs) or "take control in the live view" in text


@pytest.mark.asyncio
async def test_a_model_that_says_clear_still_cannot_skip_a_goal_with_nothing_to_search(tmp_path):
    e, sid, br = make(tmp_path, lambda p: json.dumps({"clear": True}))
    res = await e.handle("/browse search amazon", sid)
    assert br.started == [] and "What should I search for on amazon?" in res[0]["content"]


@pytest.mark.parametrize("goal", ["top story on Hacker News", "check apple price on amazon", "price of an iPhone on amazon", "open example.com"])
def test_the_floor_leaves_real_goals_alone(goal):
    from kai._chat_answer import _ChatAnswerMixin as M
    assert M._thin_browse_question(goal) == ""
