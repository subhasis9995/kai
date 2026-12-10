import pytest

from kai.brain import Brain
from kai.memory import MemoryStore
from kai.memory_cortex import MemoryCortex
from kai.memory_gate import select, wants_memory
from kai.store import Store


def test_wants_memory_greetings_and_short_queries():
    assert not wants_memory("hi")
    assert not wants_memory("hello")
    assert not wants_memory("hey")
    assert not wants_memory("thanks!")
    assert not wants_memory("good morning")
    assert not wants_memory("ok cool")
    assert not wants_memory("what")
    assert not wants_memory("hello there")


def test_wants_memory_anchors_and_content_queries():
    assert wants_memory("what's my wife's birthday")
    assert wants_memory("remember this fact")
    assert wants_memory("my project status")
    assert wants_memory("python flask architecture tutorial")
    assert wants_memory("tell me about Anita")


def test_select_threshold_and_gap_and_cap():
    cands = [
        {"text": "A", "score": 0.8},
        {"text": "B", "score": 0.65},
        {"text": "C", "score": 0.5},   # 0.8 - 0.25 = 0.55 -> C dropped due to MAX_GAP
        {"text": "D", "score": 0.2},   # dropped due to MIN_SCORE
    ]
    kept = select(cands, degraded=False)
    assert [k["text"] for k in kept] == ["A", "B"]

    # Degraded threshold is 0.5
    cands_degraded = [
        {"text": "A", "score": 0.45},
        {"text": "B", "score": 0.4},
    ]
    assert select(cands_degraded, degraded=False) == cands_degraded
    assert select(cands_degraded, degraded=True) == []


@pytest.mark.asyncio
async def test_acontext_gates_and_reinforces_only_injected_rows(tmp_path):
    st = Store(tmp_path / "test.db")

    class FakeEmbed:
        def __call__(self, text):
            # return deterministic vector
            import hashlib
            h = hashlib.md5(text.encode("utf-8")).digest()
            return "fake-tag", [float(b) / 255.0 for b in h[:16]]

        def meta(self):
            return {"degraded": False}

    embed = FakeEmbed()
    ms = MemoryStore(st, embed=embed)
    cx = MemoryCortex(st)
    brain = Brain(ms, cx, embed=embed)

    id1 = ms.add("User's wife Anita has birthday on July 14", "fact", confidence=1.0)
    id2 = ms.add("Irrelevant note about random hardware cables", "fact", confidence=0.1)

    # Greeting -> gate rejects, returns ""
    ctx_hi = await brain.acontext("hi")
    assert ctx_hi == ""
    assert ms.get(id1)["use_count"] == 0

    # Query with anchor -> passes gate, injects relevant memory, reinforces ONLY id1
    ctx_bday = await brain.acontext("what is my wife's birthday")
    assert "July 14" in ctx_bday
    assert ms.get(id1)["use_count"] == 1
    assert ms.get(id2)["use_count"] == 0
