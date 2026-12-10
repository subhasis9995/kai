import json
from types import SimpleNamespace

import pytest

from kai.chat import ChatEngine, parse_task_query
from kai.chat_cards import CardCommands
from kai.memory_cortex import MemoryCortex
from kai.store import Store
from kai.tools_registry import ToolRegistry


class DummyExecutor:
    def __init__(self, reg):
        self.reg = reg
        self.calls = []

    async def execute(self, tool, args, ctx=None, tracker=None):
        self.calls.append((tool, args))
        return SimpleNamespace(status="ok", value="done", reason="", review_id=None, error_code=None)


class DummyHands:
    def __init__(self, reg):
        self.registry = reg
        self.executor = DummyExecutor(reg)


class FakeBrowserRuns:
    KIND = "browser"

    def __init__(self, st):
        self.st = st
        self.started = []
        self._runs = {}
        self._store = SimpleNamespace(
            get=lambda rid: self._runs.get(rid),
            list=lambda kind="browser", limit=20: [r for r in self._runs.values() if r.get("kind") == kind]
        )

    def find_resumable(self, goal, origin):
        return None

    def start(self, goal, session_id=None, origin="", context="", plan=None):
        rid = f"run_{len(self._runs) + 1}"
        run_data = {
            "id": rid,
            "kind": "browser",
            "goal": goal,
            "status": "running",
            "final": "",
            "origin": origin,
            "session_id": session_id,
            "context": context,
            "plan": plan,
        }
        self._runs[rid] = run_data
        self.started.append(run_data)
        return run_data


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "test.db")
    sid = "test_sess"
    st.create_session(sid)
    br = FakeBrowserRuns(st)
    reg = ToolRegistry()
    hands = DummyHands(reg)

    calls = []

    async def llm(kind, prompt):
        calls.append((kind, prompt))
        if kind == "route":
            return json.dumps({"intent": "chat"})
        if kind == "chat_step":
            return json.dumps({"final": "Noted."})
        if "Analyze this web browsing goal" in prompt:
            if "messo" in prompt:
                return json.dumps({
                    "has_typo": True,
                    "typo": "messo",
                    "corrected": "Meesho",
                    "domain": "meesho.com",
                    "corrected_goal": "open Meesho and search for mobile phones",
                })
            if "spotfy" in prompt:
                return json.dumps({
                    "has_typo": True,
                    "typo": "spotfy",
                    "corrected": "Spotify",
                    "domain": "spotify.com",
                    "corrected_goal": "play songs on Spotify",
                })
            return json.dumps({"has_typo": False})
        if "The assistant asked the user" in prompt:
            reply = prompt.split("The user replied:")[1].splitlines()[0].lower()
            if "meesho" in reply:
                return json.dumps({"answer": "reject", "value": "Meesho"})
            if "yes" in reply:
                return json.dumps({"answer": "accept", "value": ""})
            return json.dumps({"answer": "unrelated", "value": ""})
        return "Generic response"

    async def search(query, n=5):
        return [{"title": f"{query} official", "url": f"https://www.{query.lower()}.com/", "snippet": ""}]

    engine = ChatEngine(st, llm, search=search, session=sid)
    engine.cortex = MemoryCortex(st)
    engine.browser_runs = br
    engine.card_commands = CardCommands(hands)
    return engine, st, sid, br, calls


@pytest.mark.asyncio
async def test_browse_typo_confirmation(env):
    engine, st, sid, br, _ = env
    # User types /browse with a typo in the site name
    res = await engine.handle("/browse open messo and search for mobile phones", sid)
    assert len(res) == 1
    assert "Meesho" in res[0]["content"]
    assert "typo" in res[0]["content"].lower()
    # It asked for confirmation instead of starting a broken browser run
    assert br.started == []

    # Now user confirms: "yes"
    res2 = await engine.handle("yes", sid)
    assert len(res2) == 1
    assert "browsing for" in res2[0]["content"].lower()
    assert "Meesho" in br.started[0]["context"] or "messo" in br.started[0]["context"]
    assert len(br.started) == 1
    assert "meesho" in br.started[0]["goal"].lower()


@pytest.mark.asyncio
async def test_browse_typo_correction_user_reply(env):
    engine, st, sid, br, _ = env
    # User types /browse with typo
    await engine.handle("/browse open messo and search for mobile phones", sid)
    # User says "i did a typo, it will be Meesho"
    res = await engine.handle("i did a typo, it will be Meesho", sid)
    assert len(res) == 1
    assert len(br.started) == 1
    assert "meesho" in br.started[0]["goal"].lower()


@pytest.mark.asyncio
async def test_are_you_done_status_query_reports_browser_run(env):
    engine, st, sid, br, _ = env
    # Force a browser run to be recorded for this session
    brun = br.start("open Meesho and search for mobile phones", origin=f"chat:{sid}")
    brun["status"] = "done"
    brun["final"] = "Found 12 mobile phones on Meesho starting from ₹6,999."

    # User asks "are you done?"
    q = parse_task_query("are you done?")
    assert q is not None and q.get("latest")

    res = await engine.handle("are you done?", sid)
    assert len(res) == 1
    content = res[0]["content"]
    assert "finished" in content.lower() or "done" in content.lower()
    assert "Found 12 mobile phones on Meesho" in content


@pytest.mark.asyncio
async def test_multiturn_history_includes_browser_run_outcome(env):
    engine, st, sid, br, _ = env
    # Simulate a browse message in the session
    brun = br.start("search messo and find phones", origin=f"chat:{sid}")
    brun["status"] = "done"
    brun["final"] = "Could not load messo.com. If you meant Meesho, please clarify."

    mid = await st.a.add_chat(sid, "assistant", "text", "On it. I'm browsing.", meta={"browser_run": brun["id"]})
    assert mid

    history = await engine._history(sid)
    assert "Browser run" in history
    assert "Could not load messo.com" in history


@pytest.mark.asyncio
async def test_browse_arbitrary_site_typo_dynamic(env):
    engine, st, sid, br, _ = env
    # Verify that an arbitrary, unlisted site typo is caught dynamically by the LLM
    res = await engine.handle("/browse open spotfy and play jazz", sid)
    assert len(res) == 1
    assert "Spotify" in res[0]["content"]
    assert "spotfy" in res[0]["content"]
    assert br.started == []

    # Confirming proceeds to browse with the corrected goal
    res2 = await engine.handle("yes", sid)
    assert len(res2) == 1
    assert len(br.started) == 1
    assert "spotify" in br.started[0]["goal"].lower()



@pytest.mark.asyncio
async def test_resolver_keeps_domain_only_when_search_confirms(env):
    engine, st, sid, br, _ = env
    res = await engine.handle("/browse open messo and search for mobile phones", sid)
    assert "meesho.com" in res[0]["content"]   # seen in the (stubbed) search results, not invented by the model


@pytest.mark.asyncio
async def test_confirmed_alias_is_remembered_across_chats(env):
    engine, st, sid, br, _ = env
    await engine.handle("/browse open messo and search for mobile phones", sid)
    await engine.handle("yes", sid)
    sid2 = "other_sess"
    st.create_session(sid2)
    res = await engine.handle("/browse open messo and search for shirts", sid2)
    assert "meesho" in br.started[-1]["goal"].lower()   # no second question
    assert "as you told me before" in res[0]["content"]


@pytest.mark.asyncio
async def test_unrelated_reply_drops_pending_question(env):
    engine, st, sid, br, _ = env
    await engine.handle("/browse open messo and search for mobile phones", sid)
    await engine.handle("what is the capital of France", sid)
    assert br.started == []
    assert "pending" not in await st.a.get_session_state(sid)


@pytest.mark.asyncio
async def test_browse_bang_skips_resolver(env):
    engine, st, sid, br, _ = env
    await engine.handle("/browse! open messo and search for mobile phones", sid)
    assert len(br.started) == 1


@pytest.mark.asyncio
async def test_replay_of_reported_chat(env):
    """The exact script of chat 30d0eb045af0: typo -> confirm -> browse -> 'are you done?' -> a new chat remembers."""
    engine, st, sid, br, _ = env
    r1 = await engine.handle("/browse open messo and search for mobile phones", sid)
    assert "Meesho" in r1[0]["content"] and br.started == []
    r2 = await engine.handle("i did a typo, it will be Meesho", sid)
    assert len(br.started) == 1 and "meesho" in br.started[0]["goal"].lower()
    assert "mobile phones" in br.started[0]["goal"]            # the original request is not lost
    assert "messo" in br.started[0]["context"]                 # the browser run got the conversation
    assert "browsing for" in r2[0]["content"].lower()
    br.started[0]["status"], br.started[0]["final"] = "done", "Found 12 phones."
    r3 = await engine.handle("are you done?", sid)
    assert "Found 12 phones." in r3[0]["content"]


@pytest.mark.asyncio
async def test_run_result_in_history_is_fenced_and_bounded(env):
    engine, st, sid, br, _ = env
    run = br.start("g", origin=f"chat:{sid}")
    run["status"], run["final"] = "done", "x" * 5000
    await st.a.add_chat(sid, "assistant", "text", "On it.", meta={"browser_run": run["id"]})
    h = await engine._history(sid)
    assert "<<<" in h and len(h) < 1000


@pytest.mark.asyncio
async def test_long_chat_keeps_first_request_in_summary(env):
    engine, st, sid, br, _ = env
    await st.a.add_chat(sid, "user", "text", "plan my Darjeeling trip in March")
    for i in range(20):
        await st.a.add_chat(sid, "assistant" if i % 2 else "user", "text", f"filler {i}")
    h = await engine._history(sid)
    assert "Earlier in this chat (summary)" in h
    assert "Darjeeling" in h or "Generic response" in h   # fake model answers "Generic response"; real one summarises


@pytest.mark.asyncio
async def test_card_followup_refines_last_command(env):
    engine, st, sid, br, calls = env
    seen = []

    async def fake_run(cmd, arg="", ctx=None):
        seen.append((cmd, arg))
        return "ok", []
    engine.card_commands.run = fake_run
    orig = engine.llm

    async def llm(kind, prompt):
        if "Previous command" in prompt:
            return json.dumps({"refine": True, "arg": "from:boss is:unread"})
        return await orig(kind, prompt)
    engine.llm = llm
    await engine.handle("/mail is:unread", sid)
    await engine.handle("only from my boss", sid)
    assert seen == [("mail", "is:unread"), ("mail", "from:boss is:unread")]


@pytest.mark.asyncio
async def test_run_finishing_while_chat_closed_posts_unread_and_notifies_once(env):
    engine, st, sid, br, _ = env
    seen = []
    engine.event_bus = SimpleNamespace(publish=lambda topic, data: seen.append((topic, data)))
    run = {"id": "run_9", "goal": "find phone prices", "status": "done", "final": "Cheapest is 9,999.", "origin": f"chat:{sid}"}
    await engine.on_run_finished(run)
    await engine.on_run_finished(run)   # a repeated call for the same run changes nothing
    msgs = [m for m in await st.a.get_chat(sid) if m["role"] == "assistant"]
    assert len(msgs) == 1 and "9,999" in msgs[0]["content"] and msgs[0]["meta"]["run_id"] == "run_9"
    assert (await st.a.get_session_state(sid))["last_run_ref"]["id"] == "run_9"
    assert [s for s in await st.a.list_sessions() if s["id"] == sid][0]["unread"]
    assert [t for t, _ in seen].count("notification") == 1


@pytest.mark.asyncio
async def test_run_without_chat_origin_is_ignored(env):
    engine, st, sid, *_ = env
    await engine.on_run_finished({"id": "r", "goal": "g", "status": "done", "final": "x", "origin": ""})
    assert [m for m in await st.a.get_chat(sid) if m["role"] == "assistant"] == []


@pytest.mark.asyncio
async def test_task_after_a_discussion_carries_the_earlier_constraint_to_the_planner(env, tmp_path):
    engine, st, sid, *_ = env
    await engine.handle("I only want free tools, no paid APIs", sid)
    res = await engine.handle("/task build a price tracker", sid)
    card = res[-1]
    assert card["kind"] == "ask_location" and card["content"] == "build a price tracker"   # task text untouched
    assert "free tools" in card["meta"]["context"]
    tid = await engine.start(card["id"])
    t = await st.a.get_task(tid)
    assert t["message"] == "build a price tracker" and "free tools" in t["context"]

    from kai.orchestrator import Orchestrator  # the planner prompt contains it, fenced as background
    prompts = []

    class Lib:
        def list_skills(self, q):
            return []

        def load_skill(self, n):
            return ""

    def ask(kind, prompt, **kw):
        prompts.append(prompt)
        return "1. one"

    o = Orchestrator(st, Lib(), ask, lambda *a: "", lambda *a: None, root=tmp_path)
    try:
        await o._plan(tid)
    except Exception:  # noqa: BLE001 - only the planner prompt matters here
        pass
    assert prompts and "free tools" in prompts[0] and "Task: build a price tracker" in prompts[0]


class _MailReg:
    """Registry stand-in: records mail_search queries and returns two messages."""

    def __init__(self):
        self.queries = []
        self.executor = self

    async def execute(self, tool, args, ctx=None, tracker=None):
        self.queries.append(args["query"])
        rows = [{"id": "m1", "thread_id": "t1", "from": "boss@x.com", "subject": "Budget", "snippet": "", "date": "d", "attachments": []},
                {"id": "m2", "thread_id": "t2", "from": "hr@x.com", "subject": "Leave policy", "snippet": "", "date": "d", "attachments": []}]
        return SimpleNamespace(status="ok", value=SimpleNamespace(data=rows), reason="")


@pytest.mark.asyncio
async def test_card_command_gets_a_turn_context_and_resolves_the_second_one():
    from kai.chat_cards import CardCommands, TurnContext
    reg = _MailReg()
    cc = CardCommands(reg)
    _, cards = await cc.run("mail", "")
    ctx = TurnContext(history="user: hi", last_cards=[{"from": c["from"], "subject": c["subject"]} for c in cards])
    await cc.run("mail", "the second one", ctx)
    assert reg.queries[-1] == 'from:hr@x.com subject:"Leave policy"'
    await cc.run("mail", "the second one")          # no context -> an ordinary search, unchanged behaviour
    assert reg.queries[-1] == "the second one"


@pytest.mark.asyncio
async def test_engine_passes_last_card_results_to_the_next_card_command(env):
    engine, st, sid, *_ = env
    reg = _MailReg()
    from kai.chat_cards import CardCommands
    engine.card_commands = CardCommands(reg)
    await engine.handle("/mail", sid)
    await engine.handle("/mail the second one", sid)
    assert reg.queries[-1] == 'from:hr@x.com subject:"Leave policy"'


@pytest.mark.asyncio
@pytest.mark.parametrize("phrase", ["are you done?", "so how did that go?", "did it work out yet"])
async def test_three_phrasings_of_are_you_done_report_the_latest_run(env, phrase):
    engine, st, sid, br, _ = env
    await engine.handle("/browse find phone prices on Meesho", sid)
    br.started[0]["status"], br.started[0]["final"] = "done", "Found 12 phones."
    orig = engine.llm

    async def llm(kind, prompt):
        if "progress or outcome" in prompt:
            return json.dumps({"about_run": "go" in prompt.lower() or "work" in prompt.lower() or "done" in prompt.lower()})
        return await orig(kind, prompt)
    engine.llm = llm
    res = await engine.handle(phrase, sid)
    assert "Found 12 phones" in res[-1]["content"]


@pytest.mark.asyncio
async def test_unrelated_message_is_not_taken_for_a_run_question(env):
    engine, st, sid, br, _ = env
    await engine.handle("/browse find phone prices on Meesho", sid)
    br.started[0]["status"], br.started[0]["final"] = "done", "Found 12 phones."
    orig = engine.llm

    async def llm(kind, prompt):
        if "progress or outcome" in prompt:
            return json.dumps({"about_run": False})
        return await orig(kind, prompt)
    engine.llm = llm
    res = await engine.handle("what is the capital of France", sid)
    assert "Found 12 phones" not in res[-1]["content"]


def _task_llm(engine, clear, rounds_needed=1):
    """`clear` False = every ask needs clarifying; `rounds_needed` = how many answers the fake wants before it is clear."""
    orig, seen = engine.llm, []

    async def llm(kind, prompt):
        if kind == "route":
            return json.dumps({"intent": "task"})
        if "needs clarification" in prompt:
            seen.append("clarity")
            given = prompt.count("A: ")
            ok = clear or given >= rounds_needed
            return json.dumps({"clear": ok, "question": f"Question number {given + 1}?"})
        if "The assistant asked the user" in prompt:
            reply = prompt.split("The user replied:")[1].splitlines()[0].lower()
            if "yes" in reply or "go ahead" in reply:
                return json.dumps({"answer": "accept", "value": ""})
            if "never mind" in reply or "what time" in reply:
                return json.dumps({"answer": "unrelated", "value": ""})
            return json.dumps({"answer": "accept", "value": ""})   # an open answer is often misread as "accept"
        return await orig(kind, prompt)
    engine.llm = llm
    return seen


@pytest.mark.asyncio
async def test_ambiguous_task_asks_once_then_resumes_on_any_phrasing(env):
    engine, st, sid, *_ = env
    _task_llm(engine, clear=False)
    r1 = await engine.handle("build me a price tracker", sid)
    assert r1[-1]["kind"] == "text" and "Question number 1" in r1[-1]["content"]   # asked, no proposal yet
    r2 = await engine.handle("it should be for windows", sid)
    assert r2[-1]["kind"] == "proposal" and "build me a price tracker" in r2[-1]["content"] and "for windows" in r2[-1]["content"]
    r3 = await engine.handle("build me a price tracker", sid)    # asked once per request, then a new ask is a new request
    assert r3[-1]["kind"] == "text"


@pytest.mark.asyncio
async def test_open_answer_is_never_dropped_and_questions_continue_until_clear(env):
    """Regression (chat b2456e0644d5): "Create a app" -> "platform?" -> "android app" went straight to a task named "Create a app"."""
    engine, st, sid, *_ = env
    _task_llm(engine, clear=False, rounds_needed=3)
    r1 = await engine.handle("Create a app", sid)
    assert r1[-1]["kind"] == "text" and "Question number 1" in r1[-1]["content"]
    r2 = await engine.handle("android app", sid)
    assert r2[-1]["kind"] == "text" and "Question number 2" in r2[-1]["content"]      # asks the next thing, no task yet
    r3 = await engine.handle("a habit tracker", sid)
    assert r3[-1]["kind"] == "text" and "Question number 3" in r3[-1]["content"]
    r4 = await engine.handle("offline, reminders, dark mode", sid)
    assert r4[-1]["kind"] == "proposal"
    for want in ("Create a app", "android app", "a habit tracker", "offline, reminders, dark mode"):
        assert want in r4[-1]["content"]


@pytest.mark.asyncio
async def test_clarification_rounds_are_capped(env):
    engine, st, sid, *_ = env
    _task_llm(engine, clear=False, rounds_needed=99)
    r = await engine.handle("Create a app", sid)
    for i in range(10):
        if r[-1]["kind"] == "proposal":
            break
        r = await engine.handle(f"detail {i}", sid)
    assert r[-1]["kind"] == "proposal" and "detail 0" in r[-1]["content"]


@pytest.mark.asyncio
async def test_ambiguous_task_yes_go_ahead_proposes_as_typed(env):
    engine, st, sid, *_ = env
    _task_llm(engine, clear=False)
    await engine.handle("build me a price tracker", sid)
    r = await engine.handle("just go ahead", sid)
    assert r[-1]["kind"] == "proposal" and r[-1]["content"] == "build me a price tracker"


@pytest.mark.asyncio
async def test_clear_task_is_proposed_at_once_and_unrelated_reply_drops_the_question(env):
    engine, st, sid, *_ = env
    _task_llm(engine, clear=True)
    r = await engine.handle("build a todo app in Python with SQLite", sid)
    assert r[-1]["kind"] == "proposal"
    _task_llm(engine, clear=False)
    await engine.handle("build me a price tracker", sid)
    r = await engine.handle("never mind, what time is it", sid)
    assert r[-1]["kind"] != "proposal" or "price tracker" not in r[-1]["content"]


# ---- Phase I2: resolver and honesty (PI-20..PI-23)

@pytest.mark.asyncio
async def test_plain_text_open_with_a_typo_asks_the_meesho_question(env):
    engine, st, sid, br, _ = env
    res = await engine.handle("please open messo and look for mobile phones", sid)   # no /browse
    assert "Meesho" in res[-1]["content"] and br.started == []
    await engine.handle("yes", sid)
    assert len(br.started) == 1 and "meesho" in br.started[0]["goal"].lower()


@pytest.mark.asyncio
async def test_plain_text_without_a_site_intent_costs_no_resolver_call(env):
    engine, st, sid, br, calls = env
    await engine.handle("what is the capital of France", sid)
    assert not any("Analyze this web browsing goal" in p for _, p in calls)


def test_entity_resolver_prefers_known_names_and_never_flags_exact_matches():
    from kai.resolver import resolve_entity
    people = ["Priya Sharma", "Rahul Mehta", "boss@acme.com"]
    assert resolve_entity("Priya Sharma", people) is None                    # exact (any case)
    assert resolve_entity("priya sharma", people) is None
    r = resolve_entity("Priyaa Sharma", people)
    assert r["suggestion"] == "Priya Sharma"
    assert resolve_entity("Zed Quux", people) is None                        # nothing close: no guess
    assert resolve_entity("Rahul", ["Rahul Mehta", "Rahul Mehra"]) is None   # ambiguous: do not pick one


@pytest.mark.asyncio
async def test_mail_sender_typo_is_confirmed_from_known_senders(env):
    engine, st, sid, *_ = env
    reg = _MailReg()
    from kai.chat_cards import CardCommands
    engine.card_commands = CardCommands(reg)
    await engine.handle("/mail", sid)                       # learns senders boss@x.com and hr@x.com
    res = await engine.handle("/mail from:boss@x.cm", sid)
    assert "boss@x.com" in res[-1]["content"] and reg.queries[-1] == "is:unread"     # asked, did not search yet
    await engine.handle("yes", sid)
    assert reg.queries[-1] == "from:boss@x.com"


@pytest.mark.asyncio
async def test_offline_model_asks_instead_of_browsing_the_raw_name(env):
    engine, st, sid, br, _ = env

    async def down(kind, prompt):
        raise ConnectionError("ollama is down")
    engine.llm = down
    res = await engine.handle("/browse open messo and search for mobile phones", sid)
    assert br.started == [] and "can't check" in res[-1]["content"] and "/browse!" in res[-1]["content"]
    await engine.handle("yes", sid)                  # even with the model down, a plain yes is understood
    assert len(br.started) == 1 and br.started[0]["goal"] == "open messo and search for mobile phones"


@pytest.mark.asyncio
async def test_browse_bang_still_skips_the_check_when_offline(env):
    engine, st, sid, br, _ = env

    async def down(kind, prompt):
        raise ConnectionError("down")
    engine.llm = down
    await engine.handle("/browse! open messo", sid)
    assert len(br.started) == 1


@pytest.mark.asyncio
async def test_resolve_site_tool_lists_grounded_candidates_and_degrades_without_search():
    from kai.resolver import register_resolver_tool
    from kai.tools_registry import Risk, ToolRegistry

    async def search(q, n=5):
        return [{"title": "Meesho: Online Shopping", "url": "https://www.meesho.com/", "snippet": "x"},
                {"title": "Messo blog", "url": "https://blog.example.org/p", "snippet": "y"}]
    reg = ToolRegistry()
    register_resolver_tool(reg, search)
    tool = reg.get("resolve_site") if hasattr(reg, "get") else reg._tools["resolve_site"]
    assert tool.risk == Risk.READ and tool.untrusted_output
    out = str(await tool.handler(name="messo"))
    assert "meesho.com" in out and "Meesho" in out
    reg2 = ToolRegistry()
    register_resolver_tool(reg2, None)
    assert "resolve_site" in reg2.degraded()


@pytest.mark.asyncio
async def test_model_saying_clear_does_not_skip_platform_and_purpose_for_an_app(env):
    """The rule floor: a model that calls "Create a app" clear (or is down) must still be asked for platform, then purpose."""
    engine, st, sid, *_ = env
    _task_llm(engine, clear=True)
    r1 = await engine.handle("Create a app", sid)
    assert r1[-1]["kind"] == "text" and "platform" in r1[-1]["content"].lower()
    r2 = await engine.handle("android app", sid)
    assert r2[-1]["kind"] == "text" and "what should the app do" in r2[-1]["content"].lower()
    r3 = await engine.handle("a habit tracker with reminders", sid)
    assert r3[-1]["kind"] == "proposal" and "android app" in r3[-1]["content"] and "habit tracker" in r3[-1]["content"]
