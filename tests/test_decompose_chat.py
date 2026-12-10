"""PI-65/66: the decomposed turn through the real chat path - persisted run (work board), live status, reasoning steps, sources."""
import json
from types import SimpleNamespace

import pytest
from tests.test_chat_runs import make_env
from tests.test_decompose import PLAN, TABLE, Q

from kai import work
from kai.agent_loop import Final, ScriptedModel
from kai.chat import ChatEngine
from kai.cognition import Cognition
from kai.decompose import Decomposer
from kai.tree_exec import LeafResult

HIST = "user: howrah to puri bus service\nassistant: Buses run Howrah to Puri, 10-13 hours."
EXPAND = json.dumps({"children": [{"question": f"trains from {s} to Puri", "done_when": "number, departs"} for s in ("Howrah", "Sealdah")]})


def llm_for(plan_json, expand=EXPAND):
    async def ask(kind, prompt, *, tier="local", **kw):
        return SimpleNamespace(text={"plan_tree": plan_json, "plan_expand": expand, "tree_merge": "merged", "synthesize": TABLE}[kind])
    return SimpleNamespace(ask=ask)


def engine(tmp_path, plan_json=json.dumps(PLAN), leaf=None):
    st, reg, ex, _ = make_env(tmp_path)
    st.create_session("s1")
    d = Decomposer(llm_for(plan_json), reg, ex)

    async def default_leaf(q, ctx, node):
        if q.startswith("which railway stations"):
            return LeafResult("Howrah, Sealdah https://s.example/k", [{"url": "https://s.example/k"}])
        if "Sealdah" in q:
            return LeafResult("NOT FOUND: no direct trains")
        return LeafResult(f"12801 Purushottam 22:40 https://t.example/{abs(hash(q)) % 99}", [{"url": f"https://t.example/{abs(hash(q)) % 99}"}])
    d._leaf = lambda tracker: leaf or default_leaf
    eng = ChatEngine(st, None, None, cognition=Cognition(reg, ex, llm=None, model_factory=lambda: ScriptedModel([Final("plain brain answer, not planned")])))
    eng.card_commands = SimpleNamespace(h=SimpleNamespace(registry=reg, executor=ex))
    eng.decomposer = d
    return eng, st


async def collect(eng, text=Q):
    return [e async for e in eng._agent_chat(text, "s1", HIST)]


@pytest.mark.asyncio
async def test_planned_turn_streams_steps_and_saves_traceable_reply(tmp_path):
    eng, st = engine(tmp_path)
    events = await collect(eng)
    statuses = [e["text"] for e in events if e["type"] == "status"]
    assert statuses[0] == "Plan: 3 steps" and any(s.startswith("Step ") and "/" in s for s in statuses)
    plan_ev = next(e for e in events if e["type"] == "plan")
    assert plan_ev["work"]["source"] == "runs"
    final = [e for e in events if e["type"] == "final"][-1]["message"]
    meta = final["meta"]
    assert final["content"] == TABLE and meta["agent"] == "decompose" and meta["plan_run"] == plan_ev["work"]["id"] and "work" not in meta
    assert any(ln.startswith("✓ direct trains from Kolkata to Puri") for ln in meta["steps"])
    assert any(ln.startswith("∅ ↳ trains from Sealdah to Puri") for ln in meta["steps"])
    assert [s["n"] for s in meta["sources"]] == list(range(1, len(meta["sources"]) + 1)) and meta["freshness"]["status"] == "fresh"


@pytest.mark.asyncio
async def test_run_row_shows_the_plan_on_the_work_board(tmp_path):
    eng, st = engine(tmp_path)
    events = await collect(eng)
    rid = next(e for e in events if e["type"] == "plan")["work"]["id"]
    row = next(r for r in work.run_rows(st) if r["id"] == rid)
    assert row["status"] == "done" and row["session"] == "s1" and row["progress"] == 1.0
    assert row["plan"][0] == "direct trains from Kolkata to Puri" and any(p.startswith("↳ trains from Sealdah") for p in row["plan"])
    assert row["plan_status"]["↳ trains from Sealdah to Puri"] == "empty" and row["plan_status"]["direct trains from Kolkata to Puri"] == "done"
    assert len(row["steps"]) == len(row["plan"])    # every finished item has a time for the card


def test_tree_fields_running_step_and_unique_labels():
    f = work.tree_fields({"nodes": [{"question": "a", "status": "done", "at": "2026-10-08T10:00:00+00:00"},
                                    {"question": "a", "status": "running"}, {"question": "b", "parent": "x", "status": "todo"}]})
    assert f["plan"] == ["a", "a (2)", "↳ b"] and f["step"] == "Step 2/3: a (2)" and abs(f["progress"] - 1 / 3) < 1e-9
    assert f["steps"] == [{"step": "a", "at": "2026-10-08T10:00:00+00:00"}]


@pytest.mark.asyncio
async def test_unplannable_or_simple_questions_use_the_normal_brain(tmp_path):
    eng, _ = engine(tmp_path, plan_json="garbage")
    events = await collect(eng)                       # gate says plan, planner gives up -> cognition
    assert [e for e in events if e["type"] == "final"][-1]["message"]["meta"]["agent"] == "cognition"   # the ordinary brain answered
    eng2, _ = engine(tmp_path / "b")
    events2 = await collect(eng2, "what is the capital of France")   # gate says no plan
    assert not any(e["type"] == "plan" for e in events2)


@pytest.mark.asyncio
async def test_work_board_cancel_stops_the_run(tmp_path):
    import asyncio
    holder = {}

    async def slow_leaf(q, ctx, node):
        await asyncio.sleep(30)

    eng, st = engine(tmp_path, leaf=slow_leaf)
    eng.decomposer.max_seconds = 100

    async def go():
        return [e async for e in eng._agent_chat(Q, "s1", HIST)]
    task = asyncio.create_task(go())
    for _ in range(100):                               # wait for the run row, then cancel it like the dock's Cancel button
        await asyncio.sleep(0.05)
        rows = [r for r in work.run_rows(st) if r["kind"] == "chat"]
        if rows:
            holder["rid"] = rows[0]["id"]
            break
    eng.runs.cancel(holder["rid"])
    events = await asyncio.wait_for(task, 10)
    final = [e for e in events if e["type"] == "final"][-1]["message"]
    assert "Stopped" in final["content"]
    assert eng.runs.get(holder["rid"])["status"] == "cancelled"


@pytest.mark.asyncio
async def test_findings_stream_as_a_partial_before_the_answer(tmp_path):
    """PI-71 polish: a long plan showed only 'Step k/n' for minutes; each finished lookup now streams one 'found so far' line,
    and the saved reply is the final answer alone."""
    eng, st = engine(tmp_path)
    events = await collect(eng)
    deltas = [e["text"] for e in events if e["type"] == "delta"]
    partial = "".join(deltas)
    assert partial.startswith("Found so far:") and "trains from Howrah to Puri: 12801 Purushottam 22:40" in partial
    assert "trains from Sealdah to Puri" not in partial.split("---")[0]   # an empty lookup is not a finding
    first_answer = next(i for i, e in enumerate(events) if e["type"] == "delta" and TABLE[:40] in e["text"])
    assert any(e["type"] == "delta" and e["text"].startswith("Found so far") for e in events[:first_answer])
    final = [e for e in events if e["type"] == "final"][-1]["message"]
    assert final["content"] == TABLE                           # the partial is not saved
