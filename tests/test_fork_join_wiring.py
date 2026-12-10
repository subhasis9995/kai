"""PRF-51 / PRF-52: fork-join wired into the tree runner and decomposition, the apply tool, and step scopes - written by
reading, not run.

- `TreeRunner` opens one barrier per tree, reports every planned node as it finishes and cancels the barrier on stop;
- edit steps (`workspace_edit`) wait for one batch after the read steps; a merge that needs them runs after the batch;
- the Decomposer runs edit steps in scratchpads and proposes the merged diff as ONE review card through the executor;
- `workspace_apply_changes` is internal (hidden from the brain's loop and catalog), always reviewed, confined to its roots;
- a `tool` step's loop carries `AgentScope(allowed_tools, risk_ceiling=READ)` on its Ctx (no `_ScopedExecutor` any more);
- the work board reads barrier counts for a running tree."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from kai import planner as P
from kai.agent_loop import AgentLoop, Final, ScriptedModel
from kai.decompose import EDIT_TOOL, Decomposer, is_edit, step_scope, wants_edit
from kai.errors import Validation
from kai.executor import ExecResult
from kai.multiagent_delegation import APPLY_TOOL, register_apply_tool
from kai.onebrain.catalog import Catalog
from kai.orchestrator_barrier import BarrierManager
from kai.policy import REVIEW, Ctx, decide
from kai.store import Store
from kai.taint import TaintTracker
from kai.tools_registry import INTERNAL_TAG, Risk, Tool, ToolRegistry
from kai.tree_exec import LeafResult, TreeRunner
from kai.work import barrier_progress

pytestmark = pytest.mark.fast


class P0(BaseModel):
    model_config = {"extra": "allow"}


class FakeBarriers:
    def __init__(self):
        self.created, self.done, self.cancelled = [], [], []

    async def create(self, parent, ids):
        self.created.append((parent, list(ids)))
        return "bar_1"

    async def task_completed(self, bid, sid, success, result=None):
        self.done.append((sid, success))
        return {}

    async def cancel(self, bid, reason):
        self.cancelled.append(reason)


def _tree(nodes, tools=None):
    return P.parse_tree(json.dumps({"nodes": nodes}), "goal", tools=tools)


async def _ask(kind, prompt, tier):
    return "merged"


async def test_tree_runner_reports_each_planned_node_to_one_barrier():
    tree = _tree([{"id": "n1", "question": "a facts", "kind": "lookup", "depends_on": []},
                  {"id": "n2", "question": "b facts", "kind": "lookup", "depends_on": []},
                  {"id": "n3", "question": "merge a and b", "kind": "compare", "depends_on": ["n1", "n2"]}])
    bars = FakeBarriers()

    async def leaf(q, ctx, node):
        return LeafResult(f"found {q} https://x.example/{node.id}")
    await TreeRunner(_ask, leaf, barriers=bars, run_id=lambda: "run_42", expand=False).run(tree)
    assert bars.created == [("run_42", ["n1", "n2", "n3"])]
    assert sorted(bars.done) == [("n1", True), ("n2", True), ("n3", True)]   # one report each, never twice


async def test_stopping_a_tree_cancels_its_barrier():
    tree = _tree([{"id": "n1", "question": "slow facts", "kind": "lookup", "depends_on": []},
                  {"id": "n2", "question": "more slow facts", "kind": "lookup", "depends_on": []}])
    bars = FakeBarriers()

    async def leaf(q, ctx, node):
        await asyncio.sleep(30)
    task = asyncio.create_task(TreeRunner(_ask, leaf, barriers=bars, run_id="run_1", expand=False).run(tree))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bars.cancelled == ["stopped"]


async def test_edit_steps_run_as_one_batch_after_the_reads_and_before_what_needs_them():
    tools = {EDIT_TOOL: "edit files", "doc_read_text": "read a doc"}
    tree = _tree([{"id": "n1", "question": "what the notes say", "kind": "lookup", "depends_on": []},
                  {"id": "n2", "question": "fix the typo in notes.md", "kind": "tool", "tools": [EDIT_TOOL], "depends_on": ["n1"]},
                  {"id": "n3", "question": "add a line to todo.md", "kind": "tool", "tools": [EDIT_TOOL], "depends_on": []},
                  {"id": "n4", "question": "summarise what changed", "kind": "compare", "depends_on": ["n2", "n3"]}], tools=tools)
    order, batches = [], []

    async def leaf(q, ctx, node):
        order.append(node.id)
        return LeafResult("the notes have a typo")

    async def writes(tree_, nodes):
        batches.append([n.id for n in nodes])
        order.append("batch")
        for n in nodes:
            n.status, n.finding = P.DONE, "prepared"

    async def ask(kind, prompt, tier):
        order.append("merge")
        return "merged"
    await TreeRunner(ask, leaf, write_leaves=writes, is_write=is_edit, expand=False).run(tree)
    assert batches == [["n2", "n3"]]                       # both edit steps together, once
    assert order.index("n1") < order.index("batch") < order.index("merge")
    assert tree.get("n4").status == P.DONE


async def test_read_only_trees_never_call_the_write_batch():
    tree = _tree([{"id": "n1", "question": "a", "kind": "lookup", "depends_on": []},
                  {"id": "n2", "question": "b", "kind": "lookup", "depends_on": []}])
    called = []

    async def leaf(q, ctx, node):
        return LeafResult("x")

    async def writes(tree_, nodes):
        called.append(nodes)
    await TreeRunner(_ask, leaf, write_leaves=writes, is_write=is_edit, expand=False).run(tree)
    assert called == []


class ReviewingExecutor:
    def __init__(self):
        self.calls = []

    async def execute(self, tool, args, ctx=None, tracker=None):
        self.calls.append((tool, args, ctx))
        return ExecResult("review", review_id="rev_7", reason="change set needs approval")


class FakeLLM:
    def __init__(self, replies):
        self.replies = replies

    async def ask(self, kind, prompt, tier="local", **kw):
        return SimpleNamespace(text=self.replies.get(kind, "merged"))


async def test_decomposer_edit_steps_end_in_one_review_card_and_never_touch_the_workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "notes.md").write_text("helo world\n", encoding="utf-8")
    reg = ToolRegistry()
    assert register_apply_tool(reg, [ws]) is not None
    ex = ReviewingExecutor()
    bars = BarrierManager(Store(tmp_path / "kai.db"))
    llm = FakeLLM({"tree_edit": json.dumps({"files": {"notes.md": "hello world\n"}, "summary": "fix the typo"})})
    d = Decomposer(llm, reg, ex, barriers=bars, workspace=ws, scratch_root=tmp_path / "scratch")
    tree = _tree([{"id": "n1", "question": "fix the typo in notes.md", "kind": "tool", "tools": [EDIT_TOOL], "depends_on": []},
                  {"id": "n2", "question": "add a heading to notes.md", "kind": "tool", "tools": [EDIT_TOOL], "depends_on": []}],
                 tools={EDIT_TOOL: "edit"})
    box: dict = {}
    await d._write_leaves(TaintTracker(), "run_9", box)(tree, tree.nodes)
    assert [c[0] for c in ex.calls] == [APPLY_TOOL]                     # ONE executor call, one review card
    args = ex.calls[0][1]
    assert args["files"] == {"notes.md": "hello world\n"} and "hello world" in args["diff"]
    assert box["review_id"] == "rev_7" and box["files"] == ["notes.md"]
    assert all(n.status == P.DONE and "rev_7" in n.finding for n in tree.nodes)
    assert (ws / "notes.md").read_text(encoding="utf-8") == "helo world\n"   # untouched until approved


def test_edit_steps_are_offered_only_for_edit_requests_with_a_workspace(tmp_path):
    reg = ToolRegistry()
    ws = tmp_path / "ws"
    ws.mkdir()
    d = Decomposer(FakeLLM({}), reg, None, barriers=object(), workspace=ws)
    assert not d.edits_for("fix the typo in notes.md")          # apply tool not registered: never offered (ADR-008 D5)
    register_apply_tool(reg, [ws])
    assert d.edits_for("fix the typo in notes.md") and not d.edits_for("trains from Kolkata to Puri")
    assert EDIT_TOOL in d.catalog(edits=True) and EDIT_TOOL not in d.catalog()
    assert wants_edit("please update the readme file") and not wants_edit("what is the weather")


def test_apply_tool_probe_and_confinement(tmp_path):
    reg = ToolRegistry()
    assert register_apply_tool(reg, [tmp_path / "missing"]) is None and APPLY_TOOL in reg.degraded()
    ws = tmp_path / "ws"
    ws.mkdir()
    tool = register_apply_tool(reg, [ws])
    assert tool.risk == Risk.WRITE_LOCAL and INTERNAL_TAG in tool.tags
    assert "+new" in tool.preview_fn({"files": {"a": "new"}, "diff": "+new", "summary": "s"})
    with pytest.raises(Validation):
        tool.handler(str(tmp_path), {"x.txt": "nope"})                  # outside the workspace
    assert "applied 1" in tool.handler(str(ws), {"sub/a.txt": "hi"})
    assert (ws / "sub" / "a.txt").read_text(encoding="utf-8") == "hi"


def test_apply_tool_is_always_reviewed_even_when_local_writes_are_allowed(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    tool = register_apply_tool(ToolRegistry(), [ws])
    assert decide(tool, Ctx(actor="user", autonomy="ask_external", interactive=True)).action == REVIEW


def test_internal_tools_are_hidden_from_the_loop_and_the_catalog(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    reg = ToolRegistry()
    reg.register(Tool("note_add", "add a note", P0, Risk.WRITE_LOCAL, lambda **kw: "ok"))
    register_apply_tool(reg, [ws])
    loop = AgentLoop(ScriptedModel([Final("x")]), None, reg)
    names = {t["name"] for t in loop._tools(None)}
    assert "note_add" in names and APPLY_TOOL not in names
    assert Catalog.build(reg).get(APPLY_TOOL) is None


async def test_tool_step_scope_rides_on_the_ctx(monkeypatch):
    import kai.decompose as D
    from kai.agent_loop import Act
    node = SimpleNamespace(id="n2", tools=["mail_search"], done_when="sender")
    scope = step_scope(node)
    assert scope.allowed_tools == frozenset({"mail_search"}) and scope.risk_ceiling == Risk.READ
    seen = []

    class Ex:
        async def execute(self, tool, args, ctx=None, tracker=None):
            seen.append(ctx.scope)
            return ExecResult("ok", "mail from the bank")
    reg = ToolRegistry()
    reg.register(Tool("mail_search", "search mail", P0, Risk.READ, lambda **kw: "mail"))
    model = ScriptedModel([Act("mail_search", {"q": "bank"}), Final("found the bank mail")])
    monkeypatch.setattr(D, "LLMActionModel", lambda *a, **k: model)   # a plain-callable llm gets LLMActionModel for the step
    d = Decomposer(lambda kind, prompt: "x", reg, Ex())
    res = await d._tool_leaf(TaintTracker())("bank mail", "", node)
    assert res.text == "found the bank mail"
    assert seen == [scope]                                           # the executor sees the step's scope and enforces it


def test_work_board_reads_barrier_counts(tmp_path):
    st = Store(tmp_path / "kai.db")
    assert barrier_progress(st, ["r1"]) == {}          # no barrier yet

    async def go():
        bars = BarrierManager(st)
        bid = await bars.create("r1", ["n1", "n2", "n3"])
        await bars.task_completed(bid, "n1", success=True)
    asyncio.run(go())
    assert barrier_progress(st, ["r1"]) == {"r1": {"status": "pending", "done": 1, "total": 3}}
