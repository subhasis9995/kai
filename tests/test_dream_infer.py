import json

import pytest

from kai.dream import DreamEngine
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def setup_entities_and_episodes(st, cortex):
    with st.conn:
        st.conn.execute(
            "create table if not exists cortex_entity(id integer primary key autoincrement, name text not null, norm text not null, type text not null default 'other', created_at text not null)"
        )
        st.conn.execute(
            "create table if not exists cortex_entity_alias(alias text primary key, entity_id integer not null)"
        )
        st.conn.execute(
            "create table if not exists episode_entity(episode_id integer, entity_id integer, primary key(episode_id, entity_id))"
        )
        # Entity 1 and 2
        e1 = st.conn.execute("insert into cortex_entity(name, norm, type, created_at) values ('Alice', 'alice', 'person', '2026-10-11T00:00:00')").lastrowid
        e2 = st.conn.execute("insert into cortex_entity(name, norm, type, created_at) values ('Acme', 'acme', 'org', '2026-10-11T00:00:00')").lastrowid

    # 2 episodes linking e1 and e2
    ep1 = cortex.remember_episodic("task:1", "Alice was hired as engineer at Acme", "details")
    ep2 = cortex.remember_episodic("task:2", "Alice shipped code for Acme", "details")

    with st.conn:
        st.conn.execute("insert into episode_entity(episode_id, entity_id) values (?, ?)", (ep1, e1))
        st.conn.execute("insert into episode_entity(episode_id, entity_id) values (?, ?)", (ep1, e2))
        st.conn.execute("insert into episode_entity(episode_id, entity_id) values (?, ?)", (ep2, e1))
        st.conn.execute("insert into episode_entity(episode_id, entity_id) values (?, ?)", (ep2, e2))

    return e1, e2


@pytest.mark.asyncio
async def test_infer_relation_stored(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    e1, e2 = setup_entities_and_episodes(st, cortex)

    calls = []

    async def fake_llm(kind, prompt):
        calls.append((kind, prompt))
        return json.dumps({"predicate": "works_at", "confidence": 0.9})

    engine = DreamEngine(st, cortex, llm=fake_llm)
    stored = await engine.infer_relations()
    assert stored == 1
    assert len(calls) == 1
    assert calls[0][0] == "dream_infer_relation"

    # Verify triple stored in cortex_memory
    row = st.conn.execute(
        "select subject, predicate, object, context, confidence from cortex_memory where kind='semantic' and deprecated_at is null"
    ).fetchone()
    assert row is not None
    assert row["subject"] == "Alice"
    assert row["predicate"] == "works_at"
    assert row["object"] == "Acme"
    assert row["context"] == "dream:infer"
    assert row["confidence"] == 0.6  # capped at 0.6

    # Verify journal entry
    j = engine.journal(limit=1)[0]
    assert j["phase"] == "infer"
    assert j["detail"]["predicate"] == "works_at"


@pytest.mark.asyncio
async def test_infer_relation_null_rejected(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    e1, e2 = setup_entities_and_episodes(st, cortex)

    async def fake_llm(kind, prompt):
        return json.dumps({"predicate": None, "confidence": 0.0})

    engine = DreamEngine(st, cortex, llm=fake_llm)
    stored = await engine.infer_relations()
    assert stored == 0

    # Verify pair is in dream_reject
    assert engine._rejected(str(e1), str(e2), "infer")


@pytest.mark.asyncio
async def test_infer_relation_bad_json_skipped(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    e1, e2 = setup_entities_and_episodes(st, cortex)

    async def fake_llm(kind, prompt):
        return "I am not returning JSON here."

    engine = DreamEngine(st, cortex, llm=fake_llm)
    stored = await engine.infer_relations()
    assert stored == 0
    assert not engine._rejected(str(e1), str(e2), "infer")


@pytest.mark.asyncio
async def test_infer_relation_existing_edge_no_call(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    e1, e2 = setup_entities_and_episodes(st, cortex)

    # Pre-existing active semantic triple
    cortex.remember_semantic("Alice", "employee_of", "Acme")

    called = False

    async def fake_llm(kind, prompt):
        nonlocal called
        called = True
        return json.dumps({"predicate": "works_at", "confidence": 0.9})

    engine = DreamEngine(st, cortex, llm=fake_llm)
    stored = await engine.infer_relations()
    assert stored == 0
    assert not called


@pytest.mark.asyncio
async def test_infer_relation_cap_respected(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)

    # Set up 3 pairs with 2 shared episodes each
    with st.conn:
        st.conn.execute("create table if not exists cortex_entity(id integer primary key autoincrement, name text not null, norm text not null, type text not null default 'other', created_at text not null)")
        st.conn.execute("create table if not exists episode_entity(episode_id integer, entity_id integer, primary key(episode_id, entity_id))")

    for i in range(3):
        a = st.conn.execute("insert into cortex_entity(name, norm, type, created_at) values (?, ?, 'person', '2026-10-11T00:00:00')", (f"Person{i}", f"person{i}")).lastrowid
        b = st.conn.execute("insert into cortex_entity(name, norm, type, created_at) values (?, ?, 'org', '2026-10-11T00:00:00')", (f"Org{i}", f"org{i}")).lastrowid
        ep_a = cortex.remember_episodic(f"task:{i}a", f"Person{i} and Org{i}", "")
        ep_b = cortex.remember_episodic(f"task:{i}b", f"Person{i} joins Org{i}", "")
        with st.conn:
            st.conn.execute("insert into episode_entity values (?, ?)", (ep_a, a))
            st.conn.execute("insert into episode_entity values (?, ?)", (ep_a, b))
            st.conn.execute("insert into episode_entity values (?, ?)", (ep_b, a))
            st.conn.execute("insert into episode_entity values (?, ?)", (ep_b, b))

    call_count = 0

    async def fake_llm(kind, prompt):
        nonlocal call_count
        call_count += 1
        return json.dumps({"predicate": "works_with", "confidence": 0.8})

    engine = DreamEngine(st, cortex, llm=fake_llm)
    stored = await engine.infer_relations(max_pairs=1)
    assert stored == 1
    assert call_count == 1
