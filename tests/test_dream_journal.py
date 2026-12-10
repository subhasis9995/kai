import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.dream import DreamEngine, _journal, _rejected, reject
from kai.errors import install_handlers
from kai.memory import MemoryStore
from kai.memory_api import make_memory_api
from kai.memory_cortex import MemoryCortex
from kai.store import Store
from kai.style import StyleProfile


def test_dream_journal_helpers(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    engine = DreamEngine(st, cortex, llm=None)

    # 1. Journal write and read
    engine._journal("merge", "merge_entities", {"winner": 1, "merged": 2})
    _journal(engine, "infer", "infer_relations", {"predicate": "works_with"})

    items = engine.journal(limit=10)
    assert len(items) == 2
    assert items[0]["phase"] == "infer"
    assert items[0]["action"] == "infer_relations"
    assert items[0]["detail"] == {"predicate": "works_with"}
    assert items[1]["phase"] == "merge"
    assert items[1]["detail"] == {"winner": 1, "merged": 2}

    # 2. Reject and _rejected order-independence
    assert not engine._rejected("bob", "alice", "merge")
    reject(engine, "bob", "alice", "merge")
    assert engine._rejected("alice", "bob", "merge")
    assert engine._rejected("bob", "alice", "merge")
    assert _rejected(engine, "alice", "bob", "merge")
    assert not engine._rejected("alice", "bob", "infer")  # different kind

    # 3. Old reject expiration (> 30 days)
    old_ts = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=35)).isoformat()
    with st.conn:
        st.conn.execute("update dream_reject set ts=? where kind='merge'", (old_ts,))
    assert not engine._rejected("alice", "bob", "merge", days=30)
    assert engine._rejected("alice", "bob", "merge", days=40)


def test_dream_journal_api(tmp_path):
    st = Store(tmp_path / "test.db")
    mem, au = MemoryStore(st), Audit(st)
    cortex = MemoryCortex(st)
    dream = DreamEngine(st, cortex, llm=None)
    style = StyleProfile(st, None, au, mem)

    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(mem, style, au, st, dream=dream))
    c = TestClient(app)

    dream._journal("merge", "merged_entities", {"winner": "Alice"})

    r = c.get("/api/brain/dream/journal?limit=5")
    assert r.status_code == 200
    entries = r.json().get("journal", [])
    assert len(entries) == 1
    assert entries[0]["action"] == "merged_entities"
    assert entries[0]["detail"]["winner"] == "Alice"

    r = c.post("/api/brain/dream/reject", json={"a": "entity:1", "b": "entity:2", "kind": "merge"})
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert dream._rejected("entity:1", "entity:2", "merge")
