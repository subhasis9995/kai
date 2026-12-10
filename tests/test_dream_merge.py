import re

from kai.dream import DreamEngine
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def add_entity(st, name, typ="other", aliases=()):
    with st.conn:
        st.conn.execute(
            "create table if not exists cortex_entity(id integer primary key autoincrement, name text not null, norm text not null, type text not null default 'other', created_at text not null)"
        )
        st.conn.execute(
            "create table if not exists cortex_entity_alias(alias text primary key, entity_id integer not null references cortex_entity(id))"
        )
        eid = st.conn.execute(
            "insert into cortex_entity(name, norm, type, created_at) values (?, ?, ?, ?)",
            (name, norm(name), typ, "2026-10-11T00:00:00"),
        ).lastrowid
        st.conn.execute("insert or ignore into cortex_entity_alias(alias, entity_id) values(?, ?)", (norm(name), eid))
        for a in aliases:
            st.conn.execute("insert or ignore into cortex_entity_alias(alias, entity_id) values(?, ?)", (norm(a), eid))
    return eid


class FakeEmbedder:
    def __init__(self, tag="real-model", sim=0.95):
        self.tag = tag
        self.sim = sim

    def __call__(self, text):
        if "alpha" in text.lower():
            return self.tag, [1.0, 0.0]
        return self.tag, [self.sim, (1.0 - self.sim**2) ** 0.5]


def test_alias_and_clean_norm_merge(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    engine = DreamEngine(st, cortex, llm=None)

    # 1. Alias merge: entity 1 (Alice) has alias 'ally', entity 2 (Ally) matches alias
    e1 = add_entity(st, "Alice", "person", ["ally"])
    e2 = add_entity(st, "Ally", "person")
    assert e1 < e2

    # 2. Clean norm merge: Dr. John Smith and John Smith
    e3 = add_entity(st, "Dr. John Smith", "person")
    e4 = add_entity(st, "John Smith", "person")

    merged = engine.merge_entities()
    assert merged == 2

    # Verify e2 and e4 are merged into e1 and e3
    rem = {r["id"] for r in st.conn.execute("select id from cortex_entity")}
    assert e1 in rem and e2 not in rem
    assert e3 in rem and e4 not in rem


def test_cosine_merge_with_fake_embedder(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)

    # Real embedder with sim >= 0.93 merges
    engine_real = DreamEngine(st, cortex, llm=None, embed=FakeEmbedder("real-model", sim=0.96))
    e1 = add_entity(st, "Project Alpha", "project")
    e2 = add_entity(st, "Project A", "project")
    assert engine_real.merge_entities() == 1
    rem = {r["id"] for r in st.conn.execute("select id from cortex_entity")}
    assert e1 in rem and e2 not in rem

    # Fallback embedder (hash tag) does NOT merge
    engine_fallback = DreamEngine(st, cortex, llm=None, embed=FakeEmbedder("hash:32", sim=0.99))
    add_entity(st, "Beta One", "project")
    add_entity(st, "Beta Two", "project")
    assert engine_fallback.merge_entities() == 0


def test_type_mismatch_and_rejected_pair_skipped(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    engine = DreamEngine(st, cortex, llm=None)

    # Type mismatch: org vs place
    add_entity(st, "Acme", "org")
    add_entity(st, "Acme", "place")
    assert engine.merge_entities() == 0

    # Rejected pair: same type, but in dream_reject
    e3 = add_entity(st, "Bob", "person")
    e4 = add_entity(st, "Dr. Bob", "person")
    engine.reject(str(e3), str(e4), "merge")
    assert engine.merge_entities() == 0


def test_cap_respected(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    engine = DreamEngine(st, cortex, llm=None)

    # Create 3 mergeable pairs
    for i in range(3):
        add_entity(st, f"The Corp {i} Inc", "org")
        add_entity(st, f"Corp {i}", "org")

    # Merge with cap = 2
    merged = engine.merge_entities(max_merges=2)
    assert merged == 2


def test_journal_row_content_cortex_memory_and_episode_links(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    engine = DreamEngine(st, cortex, llm=None)

    with st.conn:
        st.conn.execute("create table if not exists episode_entity(episode_id text, entity_id integer, primary key(episode_id, entity_id))")

    e1 = add_entity(st, "Batman", "person", ["dark knight"])
    e2 = add_entity(st, "The Dark Knight", "person")

    # Link e2 to episode
    with st.conn:
        st.conn.execute("insert into episode_entity(episode_id, entity_id) values('ep:1', ?)", (e2,))

    # Add active memory triple referencing e2's name
    mid = cortex.remember_semantic("The Dark Knight", "protects", "Gotham City")

    merged = engine.merge_entities()
    assert merged == 1

    # Check episode_entity moved to e1
    ep_row = st.conn.execute("select entity_id from episode_entity where episode_id='ep:1'").fetchone()
    assert ep_row["entity_id"] == e1

    # Check cortex_memory rewritten
    mem_row = st.conn.execute("select subject from cortex_memory where id=?", (mid,)).fetchone()
    assert mem_row["subject"] == "Batman"

    # Check dream_journal content
    j = engine.journal(limit=1)[0]
    assert j["phase"] == "merge"
    assert j["action"] == "merge_entities"
    assert j["detail"]["winner"] == e1
    assert j["detail"]["merged"]["id"] == e2
    assert mid in j["detail"]["rewritten_ids"]
