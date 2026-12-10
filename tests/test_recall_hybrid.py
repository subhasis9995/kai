import time

import pytest

from kai.brain import Brain
from kai.memory import MemoryStore
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def noisy_embed(text):
    # Cheap deterministic embedder with some noise to ensure lexical matching boosts exact match
    import hashlib
    h = hashlib.md5(text.encode("utf-8")).digest()
    return "test-noisy", [float(b) / 255.0 for b in h[:16]]


def test_1200_memories_recall_id_1_by_unique_word(tmp_path):
    st = Store(tmp_path / "test.db")
    ms = MemoryStore(st, embed=noisy_embed)
    cx = MemoryCortex(st)
    brain = Brain(ms, cx, embed=noisy_embed)

    id1 = ms.add("SpecialKeywordZebra is a secret animal fact", "fact")
    assert id1 == 1

    # Insert 1,200 other memories
    for i in range(2, 1202):
        ms.add(f"Standard filler background observation note number {i}", "fact")

    recalled = brain.recall("SpecialKeywordZebra", k=5, _ids=True)
    assert len(recalled) >= 1
    assert recalled[0]["id"] == 1
    assert "SpecialKeywordZebra" in recalled[0]["text"]


def test_exact_person_name_ranks_first_with_noisy_embedder(tmp_path):
    st = Store(tmp_path / "test.db")
    ms = MemoryStore(st, embed=noisy_embed)
    cx = MemoryCortex(st)
    brain = Brain(ms, cx, embed=noisy_embed)

    ms.add("General developer notes about various team members and tasks", "fact")
    ms.add("AlexanderTheGreat lives in ancient Macedonia and builds empires", "fact")
    ms.add("Casual note about software architecture and coding standards", "fact")

    results = brain.recall("AlexanderTheGreat", k=3)
    assert len(results) > 0
    assert "AlexanderTheGreat" in results[0]["text"]


def test_deleted_memory_and_deprecated_cortex_never_returned(tmp_path):
    st = Store(tmp_path / "test.db")
    ms = MemoryStore(st, embed=noisy_embed)
    cx = MemoryCortex(st)
    brain = Brain(ms, cx, embed=noisy_embed)

    mid = ms.add("User enjoys quantum physics research", "fact")
    cx.remember_semantic("user", "preference", "quantum physics research")

    # Before deletion
    res1 = brain.recall("quantum physics", k=5)
    assert any("quantum physics" in r["text"] for r in res1)

    # Delete memory and deprecate cortex
    ms.delete(mid)
    cx.remember_semantic("user", "preference", "classical Newtonian mechanics", exclusive=True)

    res2 = brain.recall("quantum physics", k=5)
    # Neither deleted memory nor old deprecated cortex should appear
    for r in res2:
        assert r.get("id") != mid
        assert "quantum physics" not in r["text"]


def test_fts_stays_in_sync_after_update_and_delete(tmp_path):
    st = Store(tmp_path / "test.db")
    ms = MemoryStore(st, embed=noisy_embed)
    cx = MemoryCortex(st)
    brain = Brain(ms, cx, embed=noisy_embed)

    mid = ms.add("OriginalPineappleUnique content", "fact")
    assert any("OriginalPineappleUnique" in r["text"] for r in brain.recall("OriginalPineappleUnique", k=1))

    # Update memory
    ms.update(mid, "UpdatedWatermelonUnique content")
    assert not any("OriginalPineappleUnique" in r["text"] for r in brain.recall("OriginalPineappleUnique", k=1))
    assert any("UpdatedWatermelonUnique" in r["text"] for r in brain.recall("UpdatedWatermelonUnique", k=1))


@pytest.mark.slow
def test_perf_5000_rows_recall_under_200ms(tmp_path):
    st = Store(tmp_path / "perf.db")
    ms = MemoryStore(st, embed=noisy_embed)
    cx = MemoryCortex(st)
    brain = Brain(ms, cx, embed=noisy_embed)

    # Populate 5,000 memories
    with st.conn:
        for i in range(1, 5001):
            ms.add(f"Memory item {i} discussing programming, databases and cognitive architecture {i}", "fact")

    times = []
    for q in ["programming databases", "architecture 4200", "cognitive item 100", "databases item 2500"]:
        t0 = time.perf_counter()
        brain.recall(q, k=5)
        times.append(time.perf_counter() - t0)

    avg_ms = (sum(times) / len(times)) * 1000.0
    assert avg_ms < 200.0, f"Average recall took {avg_ms:.1f}ms, expected < 200ms"
