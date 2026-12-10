"""C-B5: MemoryCortex.recall is the readable, ranked, registry-backed replacement for the old
`adk_tools.build_adk_toolset`'s embeddings-only `recall_memory` closure. A superseded fact must
surface with a note instead of being silently dropped just because it is no longer active."""
from kai.executor import Executor
from kai.memory_cortex import MemoryCortex, register_memory_tools
from kai.policy import Ctx
from kai.store import Store
from kai.taint import TaintTracker


def make_cortex(tmp_path):
    return MemoryCortex(Store(tmp_path / "d.db"))


def test_recall_matches_substring_across_fields(tmp_path):
    c = make_cortex(tmp_path)
    c.remember_semantic("Ann", "prefers_tone", "casual")
    c.remember_episodic("chat:1", "Ann asked about the weather in Pune")
    assert [r["object"] for r in c.recall("casual")] == ["casual"]
    assert [r["object"] for r in c.recall("Pune")] == ["Ann asked about the weather in Pune"]


def test_recall_ranks_higher_confidence_first(tmp_path):
    c = make_cortex(tmp_path)
    c.remember_semantic("Ann", "likes", "coffee", confidence=0.4, exclusive=False)
    c.remember_semantic("Ann", "likes", "tea", confidence=0.9, exclusive=False)
    rows = c.recall("likes")
    assert [r["object"] for r in rows] == ["tea", "coffee"]


def test_recall_kinds_filter_accepts_a_single_string_or_a_list(tmp_path):
    c = make_cortex(tmp_path)
    c.remember_semantic("app", "port", "9090")
    c.remember_procedural("deploy", "app", "port 9090", "success")
    assert [r["kind"] for r in c.recall("port", kinds="semantic")] == ["semantic"]
    assert {r["kind"] for r in c.recall("port", kinds=["semantic", "procedural"])} == {"semantic", "procedural"}


def test_recall_default_excludes_deprecated_nodes(tmp_path):
    c = make_cortex(tmp_path)
    c.remember_semantic("app", "port", "8080")  # exclusive predicate: superseded below
    c.remember_semantic("app", "port", "9090")
    rows = c.recall("port")
    assert [r["object"] for r in rows] == ["9090"]


def test_recall_surfaces_a_query_matching_only_the_superseded_value(tmp_path):
    """Searching for the OLD value must not come back empty just because that row is now deprecated -
    the caller needs to know the belief changed, not get silence."""
    c = make_cortex(tmp_path)
    c.remember_semantic("app", "port", "8080")
    c.remember_semantic("app", "port", "9090")  # deprecates the 8080 row (exclusive predicate)
    rows = c.recall("8080")
    assert len(rows) == 1
    assert rows[0]["object"] == "9090"
    assert rows[0]["note"] == "(superseded: 8080 -> 9090)"


def test_recall_does_not_duplicate_when_both_old_and_new_values_match(tmp_path):
    c = make_cortex(tmp_path)
    c.remember_semantic("app", "port", "9080")
    c.remember_semantic("app", "port", "9090")  # deprecates 9080; both contain "90"
    rows = c.recall("90")
    assert [r["object"] for r in rows] == ["9090"]  # one entry, no supersede note (query also matched it directly)


def test_recall_active_only_false_returns_raw_rows_without_notes(tmp_path):
    c = make_cortex(tmp_path)
    c.remember_semantic("app", "port", "8080")
    c.remember_semantic("app", "port", "9090")
    rows = c.recall("port", active_only=False)
    assert {r["object"] for r in rows} == {"8080", "9090"}
    assert all("note" not in r for r in rows)


def test_recall_respects_limit(tmp_path):
    c = make_cortex(tmp_path)
    for i in range(5):
        c.remember_semantic("x", f"pred{i}", "match value", exclusive=False)
    assert len(c.recall("match", limit=2)) == 2


# --------------------------------------------------------------------- registry tool
def env(tmp_path):
    from kai.audit import Audit
    from kai.grants import Grants
    from kai.killswitch import KillSwitch
    from kai.receipts import Receipts
    from kai.reviews import Reviews
    from kai.tools_registry import ToolRegistry
    st = Store(tmp_path / "d2.db")
    audit = Audit(st)
    cortex = MemoryCortex(st)
    reg = ToolRegistry()
    register_memory_tools(reg, cortex)
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
    return cortex, reg, ex


def test_register_memory_tools_registers_a_read_risk_tool(tmp_path):
    from kai.tools_registry import Risk
    cortex, reg, _ = env(tmp_path)
    tools = {t.name: t for t in reg.list()}
    assert "recall_memory" in tools
    assert tools["recall_memory"].risk == Risk.READ


async def test_recall_memory_tool_renders_readable_text_with_supersede_note(tmp_path):
    cortex, reg, ex = env(tmp_path)
    cortex.remember_semantic("app", "port", "8080")
    cortex.remember_semantic("app", "port", "9090")
    res = await ex.execute("recall_memory", {"query": "8080"}, Ctx(user_text="what port?"), TaintTracker())
    assert res.status == "ok"
    assert res.value == "- [semantic] app port 9090 (superseded: 8080 -> 9090)"


async def test_recall_memory_tool_reports_no_results(tmp_path):
    _cortex, reg, ex = env(tmp_path)
    res = await ex.execute("recall_memory", {"query": "nothing here"}, Ctx(user_text="?"), TaintTracker())
    assert res.status == "ok" and res.value == "No relevant memories found."
