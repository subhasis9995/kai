"""PI-63/64 (DP-4, DP-5): run a task tree - parallel ready nodes, empty not invented, expansion with caps, cancel."""
import asyncio
import json

import pytest

from kai import planner as P
from kai.tree_exec import LeafResult, TreeRunner, is_empty, leaf_sources


def tree3():
    return P.parse_tree(json.dumps({"nodes": [
        {"id": "n1", "question": "direct trains from Kolkata to Puri", "kind": "lookup", "depends_on": []},
        {"id": "n2", "question": "which stations serve Kolkata", "kind": "resolve", "depends_on": []},
        {"id": "n3", "question": "merge trains", "kind": "compare", "depends_on": ["n1", "n2"], "done_when": "table"}]}), "trains Kolkata to Puri")


def make(leaves, asks=None, **kw):
    seen = {"leaf": [], "ask": []}

    async def run_leaf(q, ctx, node):
        seen["leaf"].append((node.id, q, ctx))
        r = leaves(q) if callable(leaves) else leaves[q]
        if isinstance(r, Exception):
            raise r
        return r

    async def ask(kind, prompt, tier):
        seen["ask"].append((kind, prompt, tier))
        return (asks or {}).get(kind, "merged")
    return TreeRunner(ask, run_leaf, **kw), seen


STATIONS = "Howrah, Sealdah, Santragachi https://stations.example/kolkata"


@pytest.mark.asyncio
async def test_resolve_fans_out_one_lookup_per_station_and_merge_waits_for_them():
    leaves = {
        "direct trains from Kolkata to Puri": LeafResult("12277 Puri Shatabdi (Howrah 06:00) https://t.example/a", [{"url": "https://t.example/a"}]),
        "which stations serve Kolkata": LeafResult(STATIONS, [{"url": "https://stations.example/kolkata"}]),
        "trains from Howrah to Puri": LeafResult("12801 Purushottam 22:40", [{"url": "https://t.example/h"}]),
        "trains from Sealdah to Puri": LeafResult("NOT FOUND: no direct trains"),
        "trains from Santragachi to Puri": LeafResult("22841 Humsafar 20:10", [{"url": "https://t.example/s"}]),
    }
    asks = {"plan_expand": json.dumps({"children": [{"question": f"trains from {s} to Puri", "done_when": "number, time"} for s in ("Howrah", "Sealdah", "Santragachi")]}),
            "tree_merge": "| 12801 | Purushottam |"}
    runner, seen = make(leaves, asks)
    t = await runner.run(tree3())
    assert [n.id for n in t.nodes] == ["n1", "n2", "n3", "n2.1", "n2.2", "n2.3"]
    assert t.get("n2.2").status == P.EMPTY and t.get("n2.1").status == P.DONE
    assert t.get("n2.1").parent == "n2" and t.get("n2.1").depth == 1
    assert t.get("n3").status == P.DONE and set(t.get("n3").depends_on) >= {"n1", "n2", "n2.1", "n2.2", "n2.3"}
    order = [i for i, *_ in seen["leaf"]]
    assert order.index("n2") < order.index("n2.1")                       # children only after the list is known
    merge = next(p for k, p, _ in seen["ask"] if k == "tree_merge")
    assert "12801 Purushottam" in merge and "NOT FOUND" in merge         # empty child reported, not hidden
    assert "Howrah" in next(c for i, _, c in seen["leaf"] if i == "n2.1")  # child gets the parent's finding as context


@pytest.mark.asyncio
async def test_independent_nodes_run_in_parallel():
    gate = asyncio.Event()
    started = []

    async def run_leaf(q, ctx, node):
        started.append(node.id)
        if len(started) == 2:
            gate.set()
        await asyncio.wait_for(gate.wait(), 1)   # both must be running at once or this times out
        return LeafResult("ok")

    async def ask(kind, prompt, tier):
        return "merged"
    t = await TreeRunner(ask, run_leaf, expand=False).run(tree3())
    assert t.finished() and set(started) == {"n1", "n2"}


@pytest.mark.asyncio
async def test_empty_and_failed_nodes_are_reported_not_invented():
    runner, seen = make({"direct trains from Kolkata to Puri": LeafResult("NOT FOUND: sites blocked"),
                         "which stations serve Kolkata": RuntimeError("boom")}, expand=False)
    t = await runner.run(tree3())
    assert t.get("n1").status == P.EMPTY and "blocked" in t.get("n1").note
    assert t.get("n2").status == P.FAILED and "boom" in t.get("n2").note
    merge = next(p for k, p, _ in seen["ask"] if k == "tree_merge")
    assert merge.count("NOT FOUND") == 2 and t.get("n3").status == P.DONE


@pytest.mark.asyncio
async def test_expansion_respects_node_cap_and_marks_overflow_skipped():
    t = tree3()
    t.max_nodes = 4
    kids = [{"question": f"trains from S{i} to Puri"} for i in range(5)]
    runner, _ = make(lambda q: LeafResult(STATIONS if "stations" in q else "ok"), {"plan_expand": json.dumps({"children": kids})})
    t = await runner.run(t)
    skipped = [n for n in t.nodes if n.status == P.SKIPPED]
    ran = [n for n in t.nodes if n.status != P.SKIPPED]
    assert len(ran) <= 4 and len(skipped) == 4 and all("node limit" in n.note for n in skipped)


@pytest.mark.asyncio
async def test_expansion_stops_at_depth_limit():
    t = tree3()
    t.max_depth = 0
    runner, _ = make(lambda q: LeafResult(STATIONS if "stations" in q else "ok"),
                     {"plan_expand": json.dumps({"children": [{"question": "trains from Howrah to Puri"}]})})
    t = await runner.run(t)
    kid = t.get("n2.1")
    assert kid.status == P.SKIPPED and "depth limit" in kid.note


@pytest.mark.asyncio
async def test_bad_expand_reply_means_no_children():
    runner, _ = make(lambda q: LeafResult("ok"), {"plan_expand": "garbage"})
    t = await runner.run(tree3())
    assert len(t.nodes) == 3 and t.finished()


@pytest.mark.asyncio
async def test_time_limit_skips_remaining_work():
    now = [0.0]

    async def run_leaf(q, ctx, node):
        now[0] += 100
        return LeafResult("ok")

    async def ask(kind, prompt, tier):
        return "merged"
    t = await TreeRunner(ask, run_leaf, max_seconds=50, clock=lambda: now[0], expand=False).run(tree3())
    assert t.get("n3").status == P.SKIPPED and "time limit" in t.get("n3").note


@pytest.mark.asyncio
async def test_cancel_cancels_running_nodes_and_marks_them():
    started = asyncio.Event()

    async def run_leaf(q, ctx, node):
        started.set()
        await asyncio.sleep(30)

    async def ask(kind, prompt, tier):
        return "x"
    t = tree3()
    task = asyncio.create_task(TreeRunner(ask, run_leaf, expand=False).run(t))
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert all(n.status == P.SKIPPED and n.note == "cancelled" for n in t.nodes)


@pytest.mark.asyncio
async def test_events_carry_the_tree():
    events = []
    runner, _ = make(lambda q: LeafResult("ok"), expand=False, on_event=lambda e: events.append((e["type"], e["id"], e["status"])))
    await runner.run(tree3())
    assert ("node", "n1", "running") in events and ("node", "n1", "done") in events and events[-1][0] == "finished"


def test_helpers():
    assert is_empty("") and is_empty("not found: x") and not is_empty("12801 Purushottam")
    hist = ["ACTION web_search {}", "RESULT [1] a (https://s.example/1) - x", "ACTION read_page {}", "RESULT https://p.example/2\ntext"]
    assert leaf_sources("answer https://cited.example/z.", hist) == [{"url": "https://cited.example/z", "title": ""}]
    assert leaf_sources("answer", hist)[0]["url"] == "https://p.example/2"
    assert leaf_sources("answer", hist[:2])[0]["url"] == "https://s.example/1"
    assert leaf_sources("answer", []) == []


def test_source_numbering_is_global_and_deduped():
    t = tree3()
    t.get("n1").sources = [{"url": "https://a.example"}, {"url": "https://b.example"}]
    t.get("n2").sources = [{"url": "https://b.example/"}, {"url": "https://c.example"}]
    assert [s["url"] for s in t.source_index()] == ["https://a.example", "https://b.example", "https://c.example"]
    assert t.cites(t.get("n2")) == "[2][3]"


@pytest.mark.asyncio
async def test_rolling_pool_starts_a_dependent_without_waiting_for_the_slowest_node():
    """PI-71: n2 (fast) finishes, its dependent starts while n1 (slow) is still running - waves would have waited for n1."""
    t = P.parse_tree(json.dumps({"nodes": [
        {"id": "n1", "question": "slow lookup", "kind": "lookup"},
        {"id": "n2", "question": "fast lookup", "kind": "lookup"},
        {"id": "n3", "question": "needs the fast one", "kind": "lookup", "depends_on": ["n2"]},
        {"id": "n4", "question": "merge", "kind": "compare", "depends_on": ["n1", "n2", "n3"]}]}), "g")
    order, release = [], asyncio.Event()

    async def run_leaf(q, ctx, node):
        order.append(("start", node.id))
        if node.id == "n1":
            await asyncio.wait_for(release.wait(), 2)   # n1 only ends after n3 has started
        if node.id == "n3":
            release.set()
        return LeafResult("ok")

    async def ask(kind, prompt, tier):
        return "merged"
    out = await TreeRunner(ask, run_leaf, expand=False, max_parallel=3).run(t)
    assert out.finished() and ("start", "n3") in order and order.index(("start", "n3")) < len(order)


@pytest.mark.asyncio
async def test_expansion_drops_minor_items_but_keeps_them_if_nothing_else_is_left():
    kids = [{"question": q} for q in ("trains from Howrah to Puri", "trains from Kolkata Metro halt to Puri", "trains from Sealdah to Puri")]
    runner, _ = make(lambda q: LeafResult(STATIONS if "stations" in q else "ok"), {"plan_expand": json.dumps({"children": kids})})
    t = await runner.run(tree3())
    assert [n.question for n in t.nodes if n.parent == "n2"] == ["trains from Howrah to Puri", "trains from Sealdah to Puri"]
    only_minor = [{"question": "trains from Dum Dum Metro to Puri"}]
    runner2, _ = make(lambda q: LeafResult(STATIONS if "stations" in q else "ok"), {"plan_expand": json.dumps({"children": only_minor})})
    t2 = await runner2.run(tree3())
    assert len([n for n in t2.nodes if n.parent == "n2"]) == 1


@pytest.mark.asyncio
async def test_expansion_merges_aliases_and_ranks_main_terminals_first():
    """PI-70 polish: 'Howrah' and 'Howrah Junction (HWH)' are one station; with a node cap the main terminals must run first."""
    kids = [{"question": q} for q in ("trains from Bally to Puri", "trains from Howrah to Puri", "trains from Shalimar to Puri",
                                      "trains from Howrah Junction (HWH) to Puri", "trains from Santragachi Junction to Puri",
                                      "trains from Kolkata Terminal to Puri")]
    runner, _ = make(lambda q: LeafResult(STATIONS if "stations" in q else "ok"), {"plan_expand": json.dumps({"children": kids})})
    t = await runner.run(tree3())
    qs = [n.question for n in t.nodes if n.parent == "n2"]
    assert qs[:3] == ["trains from Howrah to Puri", "trains from Santragachi Junction to Puri", "trains from Kolkata Terminal to Puri"]
    assert "trains from Howrah Junction (HWH) to Puri" not in qs and len(qs) == 5


@pytest.mark.asyncio
async def test_merge_does_not_start_while_the_resolve_node_is_still_expanding():
    """AG-10: a sibling finishing during `plan_expand` used to start the merge before the children were attached."""
    async def run_leaf(q, ctx, node):
        if node.id == "n1":
            await asyncio.sleep(0.05)          # finishes while n2's expansion call is still out
        return LeafResult({"which stations serve Kolkata": STATIONS}.get(q, f"answer for {q}"))

    merges = []

    async def ask(kind, prompt, tier):
        if kind == "plan_expand":
            await asyncio.sleep(0.2)
            return json.dumps({"children": [{"question": "trains from Howrah to Puri"}]})
        merges.append(prompt)
        return "merged"
    t = await TreeRunner(ask, run_leaf).run(tree3())
    assert len(merges) == 1 and "answer for trains from Howrah to Puri" in merges[0]
    assert t.get("n2").status == P.DONE and "n2.1" in t.get("n3").depends_on


@pytest.mark.asyncio
async def test_a_hung_leaf_is_cut_at_the_tree_budget():
    async def run_leaf(q, ctx, node):
        await asyncio.sleep(30 if node.id == "n1" else 0)
        return LeafResult("ok")

    async def ask(kind, prompt, tier):
        return "merged"
    runner = TreeRunner(ask, run_leaf, expand=False, max_seconds=1.0)
    t = await asyncio.wait_for(runner.run(tree3()), 5)
    assert t.get("n1").status == P.SKIPPED and "time limit" in t.get("n1").note
