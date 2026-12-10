"""PI-65 (DP-6): synthesis + completeness gate, and the replay of chat c6ab9104553a (Kolkata -> stations -> per-station trains)."""
import json
from types import SimpleNamespace

import pytest

from kai import planner as P
from kai.decompose import Decomposer, fallback_answer, incomplete, synthesize, trace_lines
from kai.tree_exec import LeafResult

Q = "train service from Kolkata to Puri"
PLAN = {"nodes": [
    {"id": "n1", "question": "direct trains from Kolkata to Puri", "kind": "lookup", "depends_on": [], "done_when": "train list"},
    {"id": "n2", "question": "which railway stations serve Kolkata", "kind": "resolve", "depends_on": [], "done_when": "station names"},
    {"id": "n3", "question": "one list of all trains to Puri", "kind": "compare", "depends_on": ["n1", "n2"], "done_when": "table"}]}
TABLE = ("Trains to Puri run from Howrah and Santragachi [1][2].\n\n| Train | From | Departs |\n|---|---|---|\n"
         "| 12801 Purushottam Express | Howrah | 22:40 |\n| 22841 Humsafar | Santragachi | 20:10 |\n\nNo trains found from Sealdah.")


def finished_tree():
    t = P.parse_tree(json.dumps(PLAN), Q)
    t.get("n1").status, t.get("n1").finding, t.get("n1").sources = P.DONE, "12801 Purushottam Howrah 22:40", [{"url": "https://t.example/h"}]
    t.get("n2").status, t.get("n2").finding = P.DONE, "Howrah, Sealdah, Santragachi"
    t.nodes.append(P.Node("n2.1", "trains from Sealdah to Puri", parent="n2", depth=1, status=P.EMPTY, note="no direct trains"))
    t.nodes.append(P.Node("n2.2", "trains from Santragachi to Puri", parent="n2", depth=1, status=P.DONE, finding="22841 Humsafar 20:10", sources=[{"url": "https://t.example/s"}]))
    t.get("n3").status, t.get("n3").finding = P.DONE, "merged"
    return t


def test_gate_rejects_could_not_fetch_when_findings_exist():
    assert "nothing was found" in incomplete("I could not fetch any information about Kolkata to Puri train schedules. Check IRCTC.", finished_tree(), Q)


def test_gate_requires_gaps_to_be_stated_and_accepts_a_good_answer():
    t = finished_tree()
    assert "which parts" in incomplete("Humsafar 22841 leaves Santragachi at 20:10 and Purushottam 12801 leaves Howrah at 22:40.", t, Q)
    assert incomplete(TABLE, t, Q) == ""


def test_gate_rejects_a_first_line_that_contradicts_its_own_table():
    """Live run: 'No direct train service exists from Kolkata to Puri.' above a table of 12 Howrah/Santragachi trains."""
    bad = "No direct train service exists from Kolkata to Puri." + chr(10) * 2 + TABLE.split(chr(10) * 2, 1)[1]
    assert "own table" in incomplete(bad, finished_tree(), Q)
    assert incomplete(TABLE, finished_tree(), Q) == ""


def test_gate_rejects_not_found_leaking_into_the_answer():
    assert "NOT FOUND" in incomplete(TABLE.replace("22:40", "NOT FOUND"), finished_tree(), Q)


def test_gate_rejects_off_route_and_short():
    t = finished_tree()
    assert incomplete("ok", t, Q)
    flat = P.parse_tree(json.dumps({"nodes": [{"id": "a", "question": "direct trains Kolkata to Puri"}, {"id": "b", "question": "fares Kolkata to Puri"}]}), Q)
    flat.get("a").status, flat.get("a").finding = P.DONE, "x"
    assert "different places" in incomplete("Trains to Purulia run daily from Howrah at 22:40 and more text here to pad it out.", flat, Q)


def test_trace_lines_cover_every_node_state():
    lines = trace_lines(finished_tree())
    assert lines[0].startswith("✓ direct trains from Kolkata to Puri") and "[1]" in lines[0]
    assert any(ln.startswith("∅ ↳ trains from Sealdah to Puri") and "no direct trains" in ln for ln in lines)
    assert any(ln.startswith("✓ ↳ trains from Santragachi") and "[2]" in ln for ln in lines)


def test_fallback_answer_lists_findings_and_gaps_without_refusal():
    out = fallback_answer(finished_tree())
    assert "Purushottam" in out and "Humsafar" in out and "No result for: trains from Sealdah to Puri" in out


def ask_seq(replies):
    calls = []

    async def ask(kind, prompt, tier):
        calls.append((kind, tier, prompt))
        return replies.pop(0)
    ask.calls = calls
    return ask


@pytest.mark.asyncio
async def test_synthesis_passes_first_time_on_local():
    ask = ask_seq([TABLE])
    assert await synthesize(ask, finished_tree(), Q) == TABLE
    k, tier, prompt = ask.calls[0]
    assert (k, tier) == ("synthesize", "local") and "no result - the search found nothing (no direct trains)" in prompt and "[1] https://t.example/h" in prompt


@pytest.mark.asyncio
async def test_synthesis_retries_on_claude_when_gate_fails():
    ask = ask_seq(["I could not fetch any information about Kolkata to Puri train schedules, please check IRCTC.", TABLE])
    assert await synthesize(ask, finished_tree(), Q) == TABLE
    assert [c[1] for c in ask.calls] == ["local", "claude"] and "rejected" in ask.calls[1][2]


@pytest.mark.asyncio
async def test_synthesis_falls_back_to_findings_after_two_failures():
    ask = ask_seq(["could not find anything.", "could not find anything."])
    out = await synthesize(ask, finished_tree(), Q)
    assert "Humsafar" in out


def fake_llm(plan_json, synth=TABLE, expand=None):
    async def ask(kind, prompt, *, tier="local", **kw):
        text = {"plan_tree": plan_json, "plan_expand": expand or json.dumps({"children": []}), "tree_merge": "merged table", "synthesize": synth}[kind]
        return SimpleNamespace(text=text)
    return SimpleNamespace(ask=ask)


@pytest.mark.asyncio
async def test_replay_c6ab9104553a_plans_fans_out_per_station_and_answers(monkeypatch):
    expand = json.dumps({"children": [{"question": f"trains from {s} to Puri", "done_when": "number, departs"} for s in ("Howrah", "Sealdah", "Santragachi")]})
    d = Decomposer(fake_llm(json.dumps(PLAN), expand=expand), registry=None, executor=None)
    asked = []

    def leaf(tracker):
        async def run_leaf(q, ctx, node):
            asked.append(q)
            if q.startswith("which railway stations"):
                return LeafResult("Howrah, Sealdah, Santragachi https://s.example/k", [{"url": "https://s.example/k"}])
            if "Sealdah" in q:
                return LeafResult("NOT FOUND: no direct trains")
            return LeafResult(f"train for {q} https://t.example/{len(asked)}", [{"url": f"https://t.example/{len(asked)}"}])
        return run_leaf
    monkeypatch.setattr(d, "_leaf", leaf)
    events = [e async for e in d.stream(Q, "user: howrah to puri bus service")]
    kinds = [e["type"] for e in events]
    assert kinds[0] == "plan" and kinds[-1] == "answer" and "node" in kinds
    tree = events[-1]["tree"]
    assert [n.id for n in tree.nodes if n.parent == "n2"] == ["n2.1", "n2.2", "n2.3"]
    assert any(q == "trains from Santragachi to Puri" for q in asked)
    assert events[-1]["text"] == TABLE and tree.get("n3").status == P.DONE
    assert len(tree.source_index()) >= 3


@pytest.mark.asyncio
async def test_no_plan_when_planner_gives_up():
    d = Decomposer(fake_llm("garbage"), registry=None, executor=None)
    assert [e["type"] async for e in d.stream(Q)] == ["noplan"]


def _leaf_env(tmp_path, search_items, pages, extract):
    from pydantic import BaseModel
    from tests.test_chat_runs import make_env

    from kai.tools_registry import Risk, Tool, Untrusted

    class QArgs(BaseModel):
        query: str = ""
        n: int = 5

    class UArgs(BaseModel):
        url: str = ""
        focus: str = ""
    st, reg, ex, _ = make_env(tmp_path)
    calls = []

    def search(query, n=5):
        calls.append(("web_search", query))
        return Untrusted("web", chr(10).join(f"[{i}] {it['title']} ({it['url']})" for i, it in enumerate(search_items, 1)) or "no results", data=search_items)

    def read(url, focus=""):
        calls.append(("read_page", url))
        if url not in pages:
            raise RuntimeError("unreachable")
        return Untrusted("web", f"{url}{chr(10)}{pages[url]}")
    reg.register(Tool("web_search", "s", QArgs, Risk.READ, search, untrusted_output=True))
    reg.register(Tool("read_page", "r", UArgs, Risk.READ, read, untrusted_output=True))
    seen = []

    async def ask(kind, prompt, *, tier="local", **kw):
        seen.append((kind, tier, prompt))
        return SimpleNamespace(text=extract)
    return Decomposer(SimpleNamespace(ask=ask), reg, ex), calls, seen


@pytest.mark.asyncio
async def test_leaf_searches_reads_pages_through_the_executor_and_extracts_with_sources(tmp_path):
    """A leaf is search -> read the top pages -> one extraction call (a free loop re-read one page until its steps ran out, live)."""
    items = [{"title": "Howrah trains", "url": "https://t.example/howrah", "snippet": "x"}, {"title": "More", "url": "https://t.example/more", "snippet": "y"}]
    d, calls, seen = _leaf_env(tmp_path, items, {"https://t.example/howrah": "12801 Purushottam departs 22:40", "https://t.example/more": "22841 Humsafar 20:10"},
                               "12801 Purushottam 22:40 https://t.example/howrah")
    r = await d._leaf(None)("trains from Howrah to Puri", "", P.Node("n1", "trains from Howrah to Puri", done_when="number, departs"))
    assert [c[0] for c in calls] == ["web_search", "read_page", "read_page"] and calls[0][1] == "trains from Howrah to Puri"
    assert "Purushottam" in r.text and r.sources == [{"url": "https://t.example/howrah", "title": ""}]      # the URL the answer cites
    kind, tier, prompt = seen[0]
    assert (kind, tier) == ("tree_extract", "local") and "Humsafar" in prompt and "number, departs" in prompt


@pytest.mark.asyncio
async def test_leaf_falls_back_to_snippets_when_pages_fail_and_reports_not_found_honestly(tmp_path):
    items = [{"title": "Howrah trains", "url": "https://t.example/howrah", "snippet": "6 trains run daily"}]
    d, _, seen = _leaf_env(tmp_path, items, {}, "6 trains run daily https://t.example/howrah")
    r = await d._leaf(None)("trains from Howrah to Puri", "", P.Node("n1", "q"))
    assert "6 trains run daily" in seen[0][2] and r.sources[0]["url"] == "https://t.example/howrah"
    d2, _, _ = _leaf_env(tmp_path / "b", [], {}, "unused")
    assert (await d2._leaf(None)("q", "", P.Node("n1", "q"))).text.startswith("NOT FOUND")
    d3, _, _ = _leaf_env(tmp_path / "c", items, {"https://t.example/howrah": "nothing relevant"}, "NOT FOUND: page has no trains")
    r3 = await d3._leaf(None)("q", "", P.Node("n1", "q"))
    assert r3.text.startswith("NOT FOUND") and r3.sources == []


@pytest.mark.asyncio
async def test_nothing_found_anywhere_gives_an_honest_answer_without_calling_a_model():
    """Live run: every search came back empty and the model still wrote 'No direct train service exists ... take connecting trains'."""
    t = P.parse_tree(json.dumps(PLAN), Q)
    for n in t.nodes[:2]:
        n.status, n.note = P.EMPTY, "no results"
    t.get("n3").status, t.get("n3").finding = P.DONE, "| None | Not found |"
    ask = ask_seq([])
    out = await synthesize(ask, t, Q)
    assert ask.calls == [] and "will not guess" in out and "direct trains from Kolkata to Puri" in out


def test_search_queries_retry_with_key_words_only():
    from kai.decompose import search_queries
    assert search_queries("which major railway stations in Kolkata serve long-distance trains") == [
        "which major railway stations in Kolkata serve long-distance trains", "railway stations Kolkata long-distance trains",
        "railway stations Kolkata long-distance"]
    assert search_queries("trains Howrah Puri") == ["trains Howrah Puri"]


@pytest.mark.asyncio
async def test_leaf_retries_with_key_words_and_turns_inline_not_found_into_n_a(tmp_path):
    items = [{"title": "Howrah trains", "url": "https://t.example/howrah", "snippet": "x"}]
    d, calls, _ = _leaf_env(tmp_path, items, {"https://t.example/howrah": "12801 Purushottam 22:40"},
                            "12801 Purushottam 22:40 fare NOT FOUND: no fare in text https://t.example/howrah")
    first = {"n": 0}
    orig = d.executor.execute

    async def flaky(tool, args, ctx=None, tracker=None):
        if tool == "web_search":
            first["n"] += 1
            if first["n"] == 1:   # the long query finds nothing
                from kai.tools_registry import Untrusted
                return SimpleNamespace(status="ok", value=Untrusted("web", "no results", data=[]), reason="")
        return await orig(tool, args, ctx, tracker)
    d.executor.execute = flaky
    r = await d._leaf(None)("which major railway stations in Kolkata serve long-distance trains", "", P.Node("n1", "q"))
    assert first["n"] == 2 and "NOT FOUND" not in r.text and "fare n/a https://t.example/howrah" in r.text


@pytest.mark.asyncio
async def test_resolve_leaf_asks_for_main_names_only_and_reads_two_pages(tmp_path):
    items = [{"title": f"t{i}", "url": f"https://t.example/{i}", "snippet": "x"} for i in range(4)]
    d, calls, seen = _leaf_env(tmp_path, items, {f"https://t.example/{i}": "Howrah, Sealdah" for i in range(4)}, "Howrah, Sealdah https://t.example/0")
    await d._leaf(None)("which major railway stations serve Kolkata", "", P.Node("n1", "q", kind="resolve"))
    assert [c[0] for c in calls].count("read_page") == 2
    assert "names only" in seen[0][2] and "at most 6" in seen[0][2]
    d2, _, seen2 = _leaf_env(tmp_path / "b", items, {"https://t.example/0": "x"}, "12801 Purushottam https://t.example/0")
    await d2._leaf(None)("trains from Howrah to Puri", "", P.Node("n1", "q", kind="lookup"))
    assert "names only" not in seen2[0][2]


@pytest.mark.asyncio
async def test_leaf_never_cites_a_url_the_search_did_not_return(tmp_path):
    """Live run: the extractor's answer ended in 'https://www.rail' (cut off) and it became source [2]."""
    items = [{"title": "Howrah trains", "url": "https://t.example/howrah", "snippet": "x"}]
    d, _, _ = _leaf_env(tmp_path, items, {"https://t.example/howrah": "12801 Purushottam 22:40"}, "12801 Purushottam 22:40 https://www.rail")
    r = await d._leaf(None)("trains from Howrah to Puri", "", P.Node("n1", "q"))
    assert r.sources == [{"url": "https://t.example/howrah", "title": "Howrah trains"}]


def test_copied_times_detector():
    from kai.decompose import copied_times
    bad = "22895 Vande Bharat, departs 06:10, arrives 06:10, fare n/a 12821 Dhauli, departs 09:10, arrives 09:10"
    assert copied_times(bad)
    assert not copied_times("22895 Vande Bharat, departs 06:10, arrives 13:00 12821 Dhauli, departs 09:10, arrives 18:15")
    assert not copied_times("12805 Night Express departs 23:00 arrives 23:00")   # a single match can be real


def test_search_queries_add_a_four_word_form_last():
    from kai.decompose import search_queries
    qs = search_queries("which major railway stations in Kolkata serve long-distance trains")
    assert qs[-1] == "railway stations Kolkata long-distance" and len(qs) == 3 and qs[0].startswith("which major")


@pytest.mark.asyncio
async def test_leaf_re_extracts_once_on_local_when_arrival_equals_departure(tmp_path):
    items = [{"title": "Trains", "url": "https://t.example/a", "snippet": "x"}]
    bad = "A departs 06:10 arrives 06:10 https://t.example/a B departs 09:10 arrives 09:10"
    good = "A departs 06:10 arrives 13:00 https://t.example/a B departs 09:10 arrives 18:15"
    d, _, _ = _leaf_env(tmp_path, items, {"https://t.example/a": "A 06:10 13:00 B 09:10 18:15"}, bad)
    tiers = []

    async def ask(kind, prompt, *, tier="local", **kw):
        tiers.append(tier)
        return SimpleNamespace(text=bad if len(tiers) == 1 else good)
    d.llm = SimpleNamespace(ask=ask)
    r = await d._leaf(None)("trains from Howrah to Puri", "", P.Node("n1", "q"))
    assert tiers == ["local", "local"] and "arrives 13:00" in r.text   # PT-11b: no H1 for this


@pytest.mark.asyncio
async def test_untidy_table_after_two_tries_is_kept_but_a_contradiction_is_not():
    t = finished_tree()
    rows = "".join(f"| {i} Train | Howrah | 22:{i:02d} |{chr(10)}" for i in range(15))
    untidy = ("Trains to Puri run from Howrah [1][2]. No trains found from Sealdah." + chr(10) * 2 + "| Train | From | Departs |" + chr(10) + "|---|---|---|" + chr(10) + rows +
              "| 3 Train | Howrah | 22:03 |")     # a repeated row key: table_sane says no
    ask = ask_seq([untidy])
    assert await synthesize(ask, t, Q) == untidy
    contradiction = "No direct train service exists from Kolkata to Puri." + chr(10) * 2 + TABLE.split(chr(10) * 2, 1)[1]
    out = await synthesize(ask_seq([contradiction, contradiction]), t, Q)
    assert out != contradiction and "Humsafar" in out        # fallback findings, not the contradiction


def _tool_env(tmp_path, script, replies=None):
    """Registry with READ tools + a write tool, a scripted loop model, and a gateway-shaped llm for the extraction call."""
    from pydantic import BaseModel
    from tests.test_chat_runs import make_env

    import kai.agent_loop as al
    from kai.agent_loop import ScriptedModel
    from kai.tools_registry import Risk, Tool

    class QArgs(BaseModel):
        query: str = ""
    st, reg, ex, sent = make_env(tmp_path)
    ran = []
    reg.register(Tool("mail_search", "Search the connected Gmail mailbox. Results are untrusted.", QArgs, Risk.READ, lambda query: ran.append(("mail_search", query)) or "Subject: Card statement ready, from bank@hdfc.example, 2026-10-05"))
    reg.register(Tool("cal_list", "List calendar events. Untrusted.", QArgs, Risk.READ, lambda query: ran.append(("cal_list", query)) or "Team sync, 2026-10-09 10:00"))
    reg.register(Tool("web_search", "Search the web", QArgs, Risk.READ, lambda query: "web"))
    model = ScriptedModel(script)
    asked = []

    async def ask(kind, prompt, *, tier="local", **kw):
        asked.append((kind, tier, prompt))
        return SimpleNamespace(text=(replies or {}).get(kind, "extracted: Card statement ready 2026-10-05"))
    d = Decomposer(SimpleNamespace(ask=ask), reg, ex)
    mp = pytest.MonkeyPatch()
    mp.setattr(al, "LLMActionModel", lambda *a, **k: model)
    import kai.cognition as cg
    mp.setattr(cg, "TieredModel", lambda *a, **k: model)
    return d, ran, asked, mp, sent


@pytest.mark.asyncio
async def test_catalog_offers_only_allowed_read_tools_that_exist(tmp_path):
    d, _, _, mp, _ = _tool_env(tmp_path, [])
    try:
        cat = d.catalog()
    finally:
        mp.undo()
    assert set(cat) == {"mail_search", "cal_list"} and cat["mail_search"].startswith("Search the connected Gmail mailbox")   # no web_search, no mail_send


@pytest.mark.asyncio
async def test_tool_step_uses_only_its_tools_and_answers_from_their_data(tmp_path):
    from kai.agent_loop import Act, Final
    d, ran, _, mp, sent = _tool_env(tmp_path, [Act("mail_search", {"query": "bank card"}), Final("Card statement ready from bank@hdfc.example on 2026-10-05")])
    try:
        r = await d._leaf(None)("mail from the bank about my card", "", P.Node("n1", "q", kind="tool", tools=["mail_search"], done_when="sender, subject, date"))
    finally:
        mp.undo()
    assert ran == [("mail_search", "bank card")] and "Card statement ready" in r.text and sent == []


@pytest.mark.asyncio
async def test_tool_step_cannot_call_a_tool_outside_its_list(tmp_path):
    from kai.agent_loop import Act, Final
    d, ran, _, mp, _ = _tool_env(tmp_path, [Act("cal_list", {"query": "x"}), Act("mail_search", {"query": "bank"}), Final("done")])
    try:
        await d._leaf(None)("mail from the bank", "", P.Node("n1", "q", kind="tool", tools=["mail_search"]))
    finally:
        mp.undo()
    assert ("cal_list", "x") not in ran


@pytest.mark.asyncio
async def test_tool_step_that_runs_out_of_steps_answers_from_the_results_it_has(tmp_path):
    from kai.agent_loop import Act
    script = [Act("mail_search", {"query": f"bank {i}"}) for i in range(1, 5)]   # never finishes
    d, ran, asked, mp, _ = _tool_env(tmp_path, script)
    try:
        r = await d._leaf(None)("mail from the bank", "", P.Node("n1", "q", kind="tool", tools=["mail_search"], done_when="subject"))
    finally:
        mp.undo()
    assert r.text.startswith("extracted:") and asked[-1][0] == "tree_extract" and "Card statement ready" in asked[-1][2]


@pytest.mark.asyncio
async def test_tool_step_with_no_data_is_not_found_not_guessed(tmp_path):
    from kai.agent_loop import Final
    d, _, asked, mp, _ = _tool_env(tmp_path, [Final("I think there was an email")])
    try:
        r = await d._leaf(None)("mail from the bank", "", P.Node("n1", "q", kind="tool", tools=["mail_search"]))
    finally:
        mp.undo()
    assert r.text.startswith("NOT FOUND") and asked == []


@pytest.mark.asyncio
async def test_the_plan_gets_the_catalog_and_the_user_brief_and_survives_a_broken_context_source(tmp_path):
    d, _, asked, mp, _ = _tool_env(tmp_path, [], {"plan_tree": json.dumps(PLAN)})
    seen = []

    async def ctx(goal):
        seen.append(goal)
        return "Name: Asha. Bank: HDFC."
    d.context_fn = ctx
    try:
        events = [e async for e in d.stream(Q, "")]
    finally:
        mp.undo()
    prompt = next(p for k, t, p in asked if k == "plan_tree")
    assert seen == [Q] and "HDFC" in prompt and "- mail_search:" in prompt and events[0]["type"] == "plan"
    d2, _, asked2, mp2, _ = _tool_env(tmp_path / "b", [], {"plan_tree": json.dumps(PLAN)})

    def boom(goal):
        raise RuntimeError("profile down")
    d2.context_fn = boom
    try:
        events2 = [e async for e in d2.stream(Q, "")]
    finally:
        mp2.undo()
    assert events2[0]["type"] == "plan"


@pytest.mark.asyncio
async def test_claude_is_used_at_most_a_few_times_per_answer():
    """Live run: six sub-questions each re-extracted on H1 -> 60 k Claude tokens for one train table."""
    from kai import decompose as dc
    tiers = []

    async def ask(kind, prompt, *, tier="local", **kw):
        tiers.append(tier)
        return SimpleNamespace(text="x")
    d = Decomposer(SimpleNamespace(ask=ask), registry=None, executor=None)
    dc._claude_used.set([0])
    for _ in range(6):
        await d.ask("tree_extract", "p", "claude")
    assert tiers == ["claude"] * dc.MAX_CLAUDE_CALLS + ["local"] * (6 - dc.MAX_CLAUDE_CALLS)


# ---------------------------------------------------------------- PT-11b: Claude only where it pays off
@pytest.mark.asyncio
async def test_missing_gap_line_is_added_in_code_not_by_a_second_model_call():
    """Live: H1 retries for 'does not say which parts had no result' cost 11-12 k tokens and were often rejected again."""
    good = "Humsafar 22841 leaves Santragachi at 20:10 [2] and Purushottam 12801 leaves Howrah at 22:40 [1]."
    ask = ask_seq([good])
    out = await synthesize(ask, finished_tree(), Q)
    assert len(ask.calls) == 1 and out.startswith(good) and "No result for: trains from Sealdah to Puri" in out


@pytest.mark.asyncio
async def test_untidy_local_table_is_kept_without_a_claude_retry():
    t = finished_tree()
    rows = "".join(f"| {i} Train | Howrah | 22:{i:02d} |{chr(10)}" for i in range(15))
    untidy = ("Trains to Puri run from Howrah [1][2]. No trains found from Sealdah." + chr(10) * 2 + "| Train | From | Departs |" + chr(10) + "|---|---|---|" + chr(10) + rows +
              "| 3 Train | Howrah | 22:03 |")
    ask = ask_seq([untidy])
    assert await synthesize(ask, t, Q) == untidy and [c[1] for c in ask.calls] == ["local"]


@pytest.mark.asyncio
async def test_copied_times_retry_on_local_then_blank_the_arrivals(tmp_path):
    """Live: the copied-time re-extraction ran on H1 up to 4 times per answer (11 k tokens each) and mostly ended in n/a anyway."""
    items = [{"title": "Trains", "url": "https://t.example/a", "snippet": "x"}]
    bad = "A departs 06:10 arrives 06:10 https://t.example/a B departs 09:10 arrives 09:10"
    d, _, _ = _leaf_env(tmp_path, items, {"https://t.example/a": "A 06:10 B 09:10"}, bad)
    tiers = []

    async def ask(kind, prompt, *, tier="local", **kw):
        tiers.append(tier)
        return SimpleNamespace(text=bad)
    d.llm = SimpleNamespace(ask=ask)
    r = await d._leaf(None)("trains from Howrah to Puri", "", P.Node("n1", "q"))
    assert tiers == ["local", "local"]
    assert "departs 06:10 arrives n/a" in r.text and "departs 09:10 arrives n/a" in r.text


@pytest.mark.asyncio
async def test_tool_step_escalation_shares_the_claude_cap():
    from kai import decompose as dc
    tiers = []

    async def ask(kind, prompt, *, tier="local", **kw):
        tiers.append(tier)
        return SimpleNamespace(text="x")
    d = Decomposer(SimpleNamespace(ask=ask), registry=None, executor=None)
    dc._claude_used.set([dc.MAX_CLAUDE_CALLS])
    r = await dc._CappedLLM(d).ask("chat_step", "p", tier="claude")
    assert r.text == "x" and tiers == ["local"]


@pytest.mark.asyncio
async def test_synthesis_is_told_the_prepared_action_has_not_run_yet():
    t = finished_tree()
    t.action = "Reply to the HDFC mail: I will pay by Friday."
    ask = ask_seq([TABLE])
    await synthesize(ask, t, Q)
    assert "do not say it is already done): Reply to the HDFC mail" in ask.calls[0][2]
    assert trace_lines(t)[-1] == "→ Then: Reply to the HDFC mail: I will pay by Friday."


async def test_choice_questions_end_in_a_decision_section():
    """PO-22 (SPEC-onebrain OB-5): 'should I / which is better / X vs Y' synthesis is told to end with options, criteria, a
    recommendation, confidence and what would change it - from the findings only."""
    from kai.decompose import is_decision, synthesize
    from kai.planner import DONE, Node, Tree
    assert is_decision("pixel 9 vs iphone 16 for photos") and is_decision("should I buy a car or lease")
    assert not is_decision("trains from howrah to puri")
    seen = []

    async def ask(kind, prompt, tier="local"):
        seen.append(prompt)
        return "Pixel wins for photos [1].\n\n**Decision** ..."
    tree = Tree("pixel 9 vs iphone 16", [Node("n1", "pixel camera", status=DONE, finding="Pixel 9 camera scores 150 [1]",
                                              sources=[{"url": "https://a.example"}])])
    await synthesize(ask, tree, "pixel 9 vs iphone 16 for photos")
    assert "**Decision** section" in seen[0]
