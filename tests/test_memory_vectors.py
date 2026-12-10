"""Tests for H-C1 / ADR-019 D1: fallback vectors never overwrite real vectors."""
import json

from kai.memory import MemoryStore, is_fallback_tag
from kai.store import Store


def test_is_fallback_tag():
    assert is_fallback_tag("hash:4096") is True
    assert is_fallback_tag("hash:3") is True
    assert is_fallback_tag("real:3") is False
    assert is_fallback_tag("ollama:nomic") is False
    assert is_fallback_tag(None) is False
    assert is_fallback_tag("") is False


def test_recall_with_hash_embedder_never_overwrites_real_tag(tmp_path):
    st = Store(tmp_path / "m.db")

    # Seed row with real:3
    def real_embed(text):
        return "real:3", [1.0, 0.0, 0.0]

    ms_real = MemoryStore(st, embed=real_embed)
    mid = ms_real.add("User likes black coffee")

    row_before = ms_real.get(mid)
    assert row_before["emb_tag"] == "real:3"
    assert row_before["emb"] == json.dumps([1.0, 0.0, 0.0])

    # Now open MemoryStore with a fallback hash embedder
    def hash_embed(text):
        return "hash:3", [0.0, 1.0, 0.0]

    ms_hash = MemoryStore(st, embed=hash_embed)
    # Recall with hash embedder
    recalled = ms_hash.recall("coffee")
    assert len(recalled) == 1

    # Check DB row: must still be real:3
    row_after = ms_hash.get(mid)
    assert row_after["emb_tag"] == "real:3"
    assert row_after["emb"] == json.dumps([1.0, 0.0, 0.0])


def test_recall_with_real_embedder_updates_hash_tag(tmp_path):
    st = Store(tmp_path / "m.db")

    # Seed row with hash:3
    def hash_embed(text):
        return "hash:3", [0.0, 1.0, 0.0]

    ms_hash = MemoryStore(st, embed=hash_embed)
    mid = ms_hash.add("User drives a car")

    row_before = ms_hash.get(mid)
    assert row_before["emb_tag"] == "hash:3"

    # Now open with real embedder
    def real_embed(text):
        return "real:3", [1.0, 0.0, 0.0]

    ms_real = MemoryStore(st, embed=real_embed)
    recalled = ms_real.recall("car")
    assert len(recalled) == 1

    # Check DB row: should be updated to real:3
    row_after = ms_real.get(mid)
    assert row_after["emb_tag"] == "real:3"
    assert row_after["emb"] == json.dumps([1.0, 0.0, 0.0])


def test_row_with_no_vector_gets_whatever_tag_comes(tmp_path):
    st = Store(tmp_path / "m.db")
    MemoryStore(st)  # ensures schema

    # Insert row directly without emb / emb_tag
    with st.conn:
        cur = st.conn.execute(
            "insert into memory(text, norm, kind, source, confidence, emb, emb_tag, created_at, updated_at) "
            "values (?, ?, 'fact', '', 0.8, NULL, NULL, '2026-10-11T00:00:00Z', '2026-10-11T00:00:00Z')",
            ("User lives in Kolkata", "user lives in kolkata"),
        )
        mid = cur.lastrowid

    def hash_embed(text):
        return "hash:3", [0.5, 0.5, 0.0]

    ms_hash = MemoryStore(st, embed=hash_embed)
    recalled = ms_hash.recall("kolkata")
    assert len(recalled) == 1

    row_after = ms_hash.get(mid)
    assert row_after["emb_tag"] == "hash:3"
    assert row_after["emb"] == json.dumps([0.5, 0.5, 0.0])


def test_reembed_fallback_converts_hash_rows_when_model_is_up(tmp_path):
    st = Store(tmp_path / "m.db")

    def hash_embed(text):
        return "hash:3", [0.1, 0.2, 0.3]

    ms_hash = MemoryStore(st, embed=hash_embed)
    id1 = ms_hash.add("User likes jazz")
    id2 = ms_hash.add("User plays guitar")

    def real_embed(text):
        return "real:3", [1.0, 1.0, 1.0]

    ms_real = MemoryStore(st, embed=real_embed)
    count = ms_real.reembed_fallback()
    assert count == 2

    assert ms_real.get(id1)["emb_tag"] == "real:3"
    assert ms_real.get(id2)["emb_tag"] == "real:3"


def test_reembed_fallback_stops_early_when_embedder_returns_hash(tmp_path):
    st = Store(tmp_path / "m.db")

    def hash_embed(text):
        return "hash:3", [0.1, 0.2, 0.3]

    ms_hash = MemoryStore(st, embed=hash_embed)
    id1 = ms_hash.add("User likes jazz")

    count = ms_hash.reembed_fallback()
    assert count == 0
    assert ms_hash.get(id1)["emb_tag"] == "hash:3"


def test_reembed_api_endpoint(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kai.audit import Audit
    from kai.memory_api import make_memory_api
    from kai.style import StyleProfile

    st = Store(tmp_path / "m.db")

    def real_embed(text):
        return "real:3", [1.0, 0.0, 0.0]

    mem = MemoryStore(st, embed=real_embed)
    au = Audit(st)
    style = StyleProfile(st, None, au, mem)

    # Insert a hash-embedded row
    with st.conn:
        st.conn.execute(
            "insert into memory(text, norm, kind, source, confidence, emb, emb_tag, created_at, updated_at) "
            "values (?, ?, 'fact', '', 0.8, '[0.1, 0.2, 0.3]', 'hash:3', '2026-10-11T00:00:00Z', '2026-10-11T00:00:00Z')",
            ("User likes jazz", "user likes jazz"),
        )

    app = FastAPI()
    app.include_router(make_memory_api(mem, style, au, st))
    client = TestClient(app)

    res = client.post("/api/memory/reembed")
    assert res.status_code == 200
    assert res.json() == {"reembedded": 1}


def test_cortex_row_persists_vector_on_recall_and_hash_never_overwrites_real(tmp_path):
    from kai.brain import Brain
    from kai.memory_cortex import MemoryCortex

    st = Store(tmp_path / "m.db")
    mc = MemoryCortex(st)
    ms = MemoryStore(st)
    cid = mc.remember_semantic("Ann", "likes", "tea")

    # Initial state: emb and emb_tag are None
    row = st.conn.execute("select emb, emb_tag from cortex_memory where id=?", (cid,)).fetchone()
    assert row["emb"] is None
    assert row["emb_tag"] is None

    def real_embed(text):
        return "real:3", [1.0, 0.0, 0.0]

    b_real = Brain(ms, mc, embed=real_embed)
    recalled = b_real.recall("tea")
    assert any(r["source"] == "cortex" for r in recalled)

    # After recall with real embedder, cortex row must have emb and emb_tag
    row_real = st.conn.execute("select emb, emb_tag from cortex_memory where id=?", (cid,)).fetchone()
    assert row_real["emb_tag"] == "real:3"
    assert row_real["emb"] == json.dumps([1.0, 0.0, 0.0])

    # Now open Brain with hash fallback embedder
    def hash_embed(text):
        return "hash:3", [0.0, 1.0, 0.0]

    b_hash = Brain(ms, mc, embed=hash_embed)
    recalled_hash = b_hash.recall("tea")
    assert any(r["source"] == "cortex" for r in recalled_hash)

    # Check DB row: must still be real:3, never overwritten by hash fallback
    row_after = st.conn.execute("select emb, emb_tag from cortex_memory where id=?", (cid,)).fetchone()
    assert row_after["emb_tag"] == "real:3"
    assert row_after["emb"] == json.dumps([1.0, 0.0, 0.0])


