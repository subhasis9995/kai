"""PI-61/62 (DP-2, DP-3): plan gate and task tree."""
import json

import pytest

from kai import planner as P

MUST_PLAN = [
    "train service from Kolkata to Puri",
    "best phone under 20000 with a good camera",
    "compare iphone 15 and pixel 8",
    "flights from Delhi to Goa next week",
    "cheapest way to go from Howrah to Digha",
    "plan a 3 day trip to Darjeeling",
    "top 5 laptops for coding and their prices",
    "bus and train options Kolkata to Puri",
    "which hotels near Puri beach with price",
    "howrah to puri bus service",
]
NO_PLAN = ["hi", "thanks", "what is 2+2", "who is the pm of india", "what is photosynthesis", "/search foo bar baz",
           "tell me a joke", "status of task 3", "translate hello to bengali", "what time is it", "ok", "define entropy",
           "how are you", "what is the capital of France", "summarize my last email"]


@pytest.mark.parametrize("q", MUST_PLAN)
def test_gate_plans(q):
    assert P.should_plan(q)


@pytest.mark.parametrize("q", NO_PLAN)
def test_gate_skips(q):
    assert not P.should_plan(q)


GOOD = {"nodes": [
    {"id": "n1", "question": "direct trains from Kolkata to Puri", "kind": "lookup", "depends_on": [], "done_when": "train list"},
    {"id": "n2", "question": "which stations serve Kolkata", "kind": "resolve", "depends_on": []},
    {"id": "n3", "question": "merge all trains", "kind": "compare", "depends_on": ["n1", "n2"], "done_when": "table"}]}


def test_parse_valid_tree():
    t = P.parse_tree(json.dumps(GOOD), "g")
    assert [n.id for n in t.nodes] == ["n1", "n2", "n3"]
    assert t.get("n2").done_when.startswith("an answer to")          # default done_when
    assert [n.id for n in t.ready()] == ["n1", "n2"]                  # n3 waits for both


def test_ready_unblocks_after_dependencies_finish_even_if_empty():
    t = P.parse_tree(json.dumps(GOOD), "g")
    t.get("n1").status = P.DONE
    t.get("n2").status = P.EMPTY
    assert [n.id for n in t.ready()] == ["n3"]
    t.get("n3").status = P.DONE
    assert t.finished() and t.progress() == 1.0


@pytest.mark.parametrize("bad", [
    "not json",
    json.dumps({"nodes": []}),
    json.dumps({"nodes": [{"id": "n1", "question": "only one"}]}),
    json.dumps({"nodes": [{"id": "a", "question": "x", "depends_on": ["b"]}, {"id": "b", "question": "y", "depends_on": ["a"]}]}),
    json.dumps({"nodes": [{"id": "a", "question": "x"}, {"id": "a", "question": "y"}]}),
    json.dumps({"nodes": [{"id": "a", "question": "x", "depends_on": ["zz"]}, {"id": "b", "question": "y"}]}),
    json.dumps({"nodes": [{"id": f"n{i}", "question": f"q{i}"} for i in range(P.MAX_NODES + 1)]}),
])
def test_parse_rejects(bad):
    with pytest.raises(P.PlanError):
        P.parse_tree(bad, "g")


def test_unknown_kind_becomes_lookup():
    t = P.parse_tree(json.dumps({"nodes": [{"id": "a", "question": "x", "kind": "weird"}, {"id": "b", "question": "y"}]}), "g")
    assert t.get("a").kind == "lookup"


def test_roundtrip_dict():
    t = P.parse_tree(json.dumps(GOOD), "g")
    t.get("n1").finding, t.get("n1").sources = "found", [{"url": "https://a.b"}]
    assert P.Tree.from_dict(t.to_dict()).to_dict() == t.to_dict()


def _asker(replies):
    calls = []

    async def ask(kind, prompt, tier):
        calls.append((kind, tier, prompt))
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    ask.calls = calls
    return ask


@pytest.mark.asyncio
async def test_plan_from_local_first_try():
    ask = _asker([json.dumps(GOOD)])
    t = await P.plan(ask, "train service from Kolkata to Puri", "user: hi")
    assert t and len(t.nodes) == 3 and [c[1] for c in ask.calls] == ["local"]
    assert "Question: train service from Kolkata to Puri" in ask.calls[0][2]


@pytest.mark.asyncio
async def test_plan_retries_local_with_the_error_then_succeeds():
    ask = _asker(["nope", json.dumps(GOOD)])
    t = await P.plan(ask, "q", "")
    assert t and [c[1] for c in ask.calls] == ["local", "local"] and "rejected" in ask.calls[1][2]


@pytest.mark.asyncio
async def test_plan_escalates_to_claude_after_two_bad_local_replies():
    ask = _asker(["nope", json.dumps({"nodes": [{"id": "a", "question": "x"}]}), json.dumps(GOOD)])
    t = await P.plan(ask, "q", "")
    assert t and [c[1] for c in ask.calls] == ["local", "local", "claude"]


@pytest.mark.asyncio
async def test_plan_none_when_nobody_delivers():
    ask = _asker(["nope", "nope", "nope"])
    assert await P.plan(ask, "q", "") is None


@pytest.mark.asyncio
async def test_plan_survives_model_outage():
    ask = _asker([RuntimeError("down"), RuntimeError("claude down")])
    assert await P.plan(ask, "q", "") is None
    assert [c[1] for c in ask.calls] == ["local", "claude"]


def test_last_merge_step_waits_for_every_step_even_if_the_model_forgot():
    """Live bug (chat run ee4cfb94634e): the merge depended only on one lookup, so stations resolved later were never merged."""
    raw = {"nodes": [
        {"id": "n1", "question": "which stations serve Kolkata", "kind": "resolve", "depends_on": []},
        {"id": "n2", "question": "trains from Kolkata to Puri", "kind": "lookup", "depends_on": ["n1"]},
        {"id": "n3", "question": "one list of trains", "kind": "compare", "depends_on": ["n2"]}]}
    t = P.parse_tree(json.dumps(raw), "g")
    assert set(t.get("n3").depends_on) == {"n1", "n2"}
    assert t.get("n1").depends_on == [] and t.get("n2").depends_on == ["n1"]          # nothing else changed, no cycle


def test_merge_normalisation_never_creates_a_cycle_with_two_merges():
    raw = {"nodes": [{"id": "a", "question": "x", "kind": "lookup"}, {"id": "m1", "question": "merge a", "kind": "compare", "depends_on": ["a"]},
                     {"id": "m2", "question": "merge m1", "kind": "compute", "depends_on": ["m1"]}]}
    t = P.parse_tree(json.dumps(raw), "g")
    assert t.get("m1").depends_on == ["a"] and set(t.get("m2").depends_on) == {"m1", "a"}


def test_a_which_stations_question_is_a_resolve_step_even_if_labelled_lookup():
    """Live run: the L model called 'which railway stations serve Kolkata' a lookup, so nothing fanned out per station."""
    raw = {"nodes": [{"id": "n1", "question": "which railway stations serve Kolkata", "kind": "lookup"},
                     {"id": "n2", "question": "which trains run from Howrah to Puri", "kind": "lookup"},
                     {"id": "n3", "question": "fares from Kolkata to Puri", "kind": "lookup"},
                     {"id": "n4", "question": "which stations have the cheapest fares", "kind": "lookup"},
                     {"id": "n5", "question": "merge", "kind": "compare"}]}
    t = P.parse_tree(json.dumps(raw), "g")
    assert [t.get(i).kind for i in ("n1", "n2", "n3", "n4")] == ["resolve", "lookup", "lookup", "lookup"]


CATALOG = {"mail_search": "Search the connected Gmail mailbox", "cal_list": "List calendar events"}


def test_tool_steps_keep_only_offered_tools_and_fall_back_to_the_web():
    """TH-4: a `tool` step names READ tools from the catalog; an unknown tool is dropped, a step left with none becomes a web lookup."""
    raw = {"nodes": [
        {"id": "n1", "question": "mail from the bank", "kind": "tool", "tools": ["mail_search", "mail_send", "rm_rf"]},
        {"id": "n2", "question": "my next meeting", "kind": "tool", "tools": ["calendar_magic"]},
        {"id": "n3", "question": "weather", "kind": "tool", "tools": ["cal_list"]},
        {"id": "n4", "question": "merge", "kind": "compare"}]}
    t = P.parse_tree(json.dumps(raw), "g", tools=CATALOG)
    assert (t.get("n1").kind, t.get("n1").tools) == ("tool", ["mail_search"])
    assert (t.get("n2").kind, t.get("n2").tools) == ("lookup", [])
    assert (t.get("n3").kind, t.get("n3").tools) == ("tool", ["cal_list"])
    t2 = P.parse_tree(json.dumps(raw), "g")            # no catalog offered: everything is a web lookup
    assert all(n.kind != "tool" for n in t2.nodes) and P.Tree.from_dict(t.to_dict()).get("n1").tools == ["mail_search"]


@pytest.mark.asyncio
async def test_plan_prompt_carries_the_tool_catalog_and_the_user_brief():
    ask = _asker([json.dumps(GOOD)])
    await P.plan(ask, "mail from the bank and my next meeting", "user: hi", tools=CATALOG, brief="Name: Asha. Bank: HDFC.")
    prompt = ask.calls[0][2]
    assert "- mail_search: Search the connected Gmail mailbox" in prompt and "About the user" in prompt and "HDFC" in prompt
    assert prompt.rstrip().endswith("Question: mail from the bank and my next meeting")


# ---------------------------------------------------------------- PT-12: a plan may end in a prepared action, never run inside it
def test_then_becomes_the_prepared_action_and_is_not_a_node():
    raw = json.dumps({"nodes": [{"id": "n1", "question": "latest mail from HDFC bank about my card", "kind": "tool", "tools": ["mail_search"]},
                                {"id": "n2", "question": "summary of that mail", "kind": "compare", "depends_on": ["n1"]}],
                      "then": "Reply to that HDFC mail saying thanks, I will pay by Friday"})
    t = P.parse_tree(raw, "reply to the hdfc mail", tools={"mail_search": "search mail"})
    assert t.action == "Reply to that HDFC mail saying thanks, I will pay by Friday"
    assert [n.id for n in t.nodes] == ["n1", "n2"]
    assert P.Tree.from_dict(t.to_dict()).action == t.action


def test_a_write_node_from_a_small_model_is_lifted_out_of_the_tree():
    raw = json.dumps({"nodes": [{"id": "n1", "question": "latest mail from HDFC bank", "kind": "tool", "tools": ["mail_search"]},
                                {"id": "n2", "question": "what the mail asks for", "kind": "lookup", "depends_on": ["n1"]},
                                {"id": "n3", "question": "reply to the HDFC mail with a thank-you", "kind": "action", "depends_on": ["n1", "n2"]}]})
    t = P.parse_tree(raw, "check the HDFC mail and reply with thanks", tools={"mail_search": "search mail"})
    assert t.action == "reply to the HDFC mail with a thank-you"
    assert "n3" not in [n.id for n in t.nodes] and all("n3" not in n.depends_on for n in t.nodes)
    assert all(n.kind != "action" for n in t.nodes)


def test_a_plan_without_an_action_has_none():
    t = P.parse_tree(json.dumps({"nodes": [{"id": "a", "question": "x one"}, {"id": "b", "question": "x two"}]}), "q")
    assert t.action == ""


def test_then_is_dropped_when_it_is_an_answer_or_the_user_asked_for_no_action():
    """Live (fake Google): for 'any mail from my bank ... and my calendar tomorrow' the local planner put its ANSWER in "then",
    and an extra loop run followed the answer."""
    nodes = [{"id": "n1", "question": "mail from the bank about the card", "kind": "tool", "tools": ["mail_search"]},
             {"id": "n2", "question": "summary", "kind": "compare", "depends_on": ["n1"]}]
    tools = {"mail_search": "search mail"}
    answer_like = json.dumps({"nodes": nodes, "then": "I found the latest mail from your bank about your card: statement ready"})
    assert P.parse_tree(answer_like, "reply to the bank mail that I will pay", tools=tools).action == ""
    no_ask = json.dumps({"nodes": nodes, "then": "Reply to the bank mail saying thanks"})
    assert P.parse_tree(no_ask, "any mail from my bank about the card, and what is on my calendar tomorrow?", tools=tools).action == ""
    ok = P.parse_tree(no_ask, "find the bank mail about my card and reply that I will pay by Friday", tools=tools)
    assert ok.action == "Reply to the bank mail saying thanks"
