"""PD-11 / DB-M2: one recall over MemoryStore + MemoryCortex."""
from tests.test_brain_recall_fixture import semantic

from kai.brain import Brain
from kai.memory import MemoryStore
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def mk(tmp_path, embed=semantic):
    st = Store(tmp_path / "d.db")
    ms, cx = MemoryStore(st, embed=embed), MemoryCortex(st)
    return ms, cx, Brain(ms, cx, embed)


def test_same_fact_in_both_stores_returns_once(tmp_path):
    ms, cx, b = mk(tmp_path)
    ms.add("User has a pet dog Bruno", "fact")
    cx.remember_semantic("user", "has_pet", "dog Bruno")
    out = b.recall("pet puppy", k=5)
    assert len(out) == 1 and "Bruno" in out[0]["text"]


def test_ordered_by_score_with_shape(tmp_path):
    ms, cx, b = mk(tmp_path)
    ms.add("User drinks coffee", "habit")
    cx.remember_semantic("user", "lives_in", "Pune city home")
    out = b.recall("home city", k=5)
    assert out[0]["source"] == "cortex" and "Pune" in out[0]["text"]
    assert set(out[0]) >= {"text", "source", "kind", "score", "ts"}
    assert [o["score"] for o in out] == sorted((o["score"] for o in out), reverse=True)


def test_superseded_cortex_fact_not_returned(tmp_path):
    ms, cx, b = mk(tmp_path)
    cx.remember_semantic("user", "theme", "dark appearance")
    cx.remember_semantic("user", "theme", "night theme appearance")
    texts = [o["text"] for o in b.recall("theme appearance", k=5)]
    assert not any("dark appearance" in t for t in texts)


def test_kinds_filter_and_k(tmp_path):
    ms, cx, b = mk(tmp_path)
    ms.add("User likes coffee", "habit")
    cx.remember_semantic("user", "drink", "coffee")
    assert all(o["source"] == "cortex" for o in b.recall("coffee drink", kinds=["semantic"]))
    assert len(b.recall("coffee drink", k=1)) == 1


def test_context_respects_share_flag(tmp_path):
    ms, cx, b = mk(tmp_path)
    ms.add("User has a pet dog", "fact")
    assert b.context("pet puppy") and b.context("pet puppy", for_claude=True) == ""
    ms.set_share_with_claude(True)
    assert b.context("pet puppy", for_claude=True)


def test_recall_memory_tool_uses_brain(tmp_path):
    from kai.memory_cortex import register_memory_tools
    from kai.tools_registry import ToolRegistry
    ms, cx, b = mk(tmp_path)
    ms.add("User has a pet dog Bruno", "fact")
    reg = ToolRegistry()
    register_memory_tools(reg, cx, b)
    fn = reg.get("recall_memory").handler
    assert "Bruno" in fn("puppy")


def _age(ms, mid, days):
    import datetime
    t = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)).isoformat()
    with ms.st.conn:
        ms.st.conn.execute("update memory set updated_at=?, last_used=? where id=?", (t, None, mid))


def test_old_unused_scores_below_recent(tmp_path):
    ms, cx, b = mk(tmp_path)
    old = ms.add("User pet dog loves coffee", "habit")
    ms.add("User pet puppy learning Spanish", "habit")
    _age(ms, old, 400)
    out = b.recall("pet puppy", k=5, min_sim=0.0)
    ids = {o["text"]: o["score"] for o in out}
    assert ids["User pet puppy learning Spanish"] > ids["User pet dog loves coffee"]


def test_pinned_never_decays(tmp_path):
    ms, cx, b = mk(tmp_path)
    a = ms.add("User pet dog loves coffee", "habit")
    ms.add("User pet puppy learning Spanish", "habit")
    _age(ms, a, 2000)
    ms.pin(a)
    _age(ms, a, 2000)
    sc = {o["text"]: o["score"] for o in b.recall("pet", k=5, min_sim=0.0)}
    assert sc["User pet dog loves coffee"] >= sc["User pet puppy learning Spanish"]


def test_use_bonus_and_half_life_config(tmp_path):
    ms, cx, b = mk(tmp_path)
    a, c = ms.add("User pet dog loves coffee", "fact"), ms.add("User pet puppy learning Spanish", "fact")
    base = {o["text"]: o["score"] for o in b.recall("pet", k=5, min_sim=0.0)}
    with ms.st.conn:
        ms.st.conn.execute("update memory set use_count=20 where id=?", (a,))
    after = {o["text"]: o["score"] for o in b.recall("pet", k=5, min_sim=0.0)}
    assert after["User pet dog loves coffee"] > base["User pet dog loves coffee"]
    _age(ms, c, 90)
    ms.st.set_setting("brain.half_life.fact", 30)
    short = {o["text"]: o["score"] for o in b.recall("pet", k=5, min_sim=0.0)}
    assert short["User pet puppy learning Spanish"] < base["User pet puppy learning Spanish"] * 0.2


# ---------------------------------------------------------------- PD-32 graph expansion
def onehot(text):
    import zlib
    v = [0.0] * 100003
    v[zlib.crc32(text.lower().encode()) % 100003] = 1.0
    return "oh", v


def graph_brain(tmp_path):
    from kai.entities import EntityStore
    ms, cx, _ = mk(tmp_path, onehot)
    es = EntityStore(ms.st)
    es.upsert("Anita", "person")
    es.upsert("Meesho", "org")
    cx.remember_semantic("Anita", "works_at", "Meesho")
    cx.remember_semantic("Meesho", "located_in", "Bengaluru")
    cx.remember_semantic("Bengaluru", "has_weather", "pleasant")
    return Brain(ms, cx, onehot, entities=es), cx


def graph_texts(out):
    return [o["text"] for o in out if o["source"] == "graph"]


def test_two_hop_fact_only_when_hops_is_two(tmp_path):
    b, _ = graph_brain(tmp_path)
    assert graph_texts(b.recall("tell me about Anita", k=10, hops=0)) == []
    h1 = graph_texts(b.recall("tell me about Anita", k=10, hops=1))
    assert h1 == ["Anita works at Meesho"]
    h2 = graph_texts(b.recall("tell me about Anita", k=10, hops=2))
    assert "Meesho located in Bengaluru" in h2 and "Anita works at Meesho" in h2
    assert not any("pleasant" in t for t in h2)   # 3rd hop never


def test_hop_distance_ranks_lower(tmp_path):
    b, _ = graph_brain(tmp_path)
    g = [o for o in b.recall("tell me about Anita", k=10, hops=2) if o["source"] == "graph"]
    assert g[0]["hop"] == 1 and g[1]["hop"] == 2 and g[0]["score"] > g[1]["score"]


def test_graph_bound_is_respected(tmp_path):
    b, cx = graph_brain(tmp_path)
    for i in range(80):
        cx.remember_semantic("Anita", f"knows_{i}", f"Person{i}")
    g = graph_texts(b.recall("tell me about Anita", k=100, hops=2))
    assert len(g) == 40


def test_superseded_triple_not_in_graph(tmp_path):
    b, cx = graph_brain(tmp_path)
    cx.remember_semantic("Anita", "status", "intern")
    cx.remember_semantic("Anita", "status", "manager")
    assert not any("intern" in t for t in graph_texts(b.recall("tell me about Anita", k=20, hops=1)))


# ---------------------------------------------------------------- PD-33 contradictions
def test_superseded_fact_never_in_default_recall_history_on_demand(tmp_path):
    ms, cx, b = mk(tmp_path, onehot)
    cx.remember_semantic("user", "theme", "dark")
    cx.remember_semantic("user", "theme", "light")
    texts = [o["text"] for o in b.recall("user theme light", k=10, min_sim=0.0)]
    assert "user theme light" in texts and "user theme dark" not in texts
    h = b.history("user", "theme")
    assert [x["object"] for x in h] == ["dark", "light"] and h[0]["superseded_by"] == h[1]["id"] and h[1]["deprecated_at"] is None


def test_dream_prune_keeps_recent_history(tmp_path):
    from kai.dream import DreamEngine
    ms, cx, b = mk(tmp_path, onehot)
    cx.remember_semantic("user", "theme", "dark")
    cx.remember_semantic("user", "theme", "light")
    eng = DreamEngine(store=ms.st, cortex=cx, llm=None)
    assert eng.synaptic_pruning() == 0 and len(b.history("user", "theme")) == 2
    with ms.st.conn:   # a year later the superseded row may go
        ms.st.conn.execute("update cortex_memory set created_at='2020-01-01T00:00:00+00:00' where object='dark'")
    assert eng.synaptic_pruning() == 1 and len(b.history("user", "theme")) == 1
