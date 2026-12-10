"""PD-01 / DBF-1: recall-quality fixture. Hash embeddings miss synonyms; a semantic embedder must not."""
import json
import pathlib

from kai.memory import MemoryStore
from kai.store import Store

FX = json.loads((pathlib.Path(__file__).parent / "fixtures" / "brain_recall.json").read_text())
_CONCEPTS = [{"live", "home", "city", "pune"}, {"dark", "night", "theme", "appearance"}, {"coffee", "caffeinated", "drink"},
             {"spanish", "foreign", "language", "studying", "learning"}, {"dog", "pet", "puppy", "bruno"},
             {"backend", "engineer", "developer", "occupation", "software", "job"}, {"marathon", "running", "race", "ambition"},
             {"wife", "spouse", "anita"}, {"spicy", "hot", "cuisine", "food"}, {"honda", "automobile", "vehicle", "car"}]


def semantic(text):
    import re
    ws = set(re.findall(r"[a-z]+", text.lower()))
    return "fake-sem", [1.0 if ws & c else 0.0 for c in _CONCEPTS]


def _hits(tmp_path, embed):
    ms = MemoryStore(Store(tmp_path / "d.db"), embed=embed)
    for m in FX["memories"]:
        ms.add(m["text"], m["kind"])
    out = []
    for q in FX["queries"]:
        got = ms.recall(q["q"], k=3, min_sim=0.01)
        out.append((q, any(q["expect"].lower() in g["text"].lower() for g in got)))
    return out


def test_fixture_shape():
    assert len(FX["queries"]) == 20 and sum(q["synonym"] for q in FX["queries"]) == 10


def test_hash_embeddings_fail_synonym_cases(tmp_path):
    res = _hits(tmp_path, MemoryStore.__init__.__defaults__[0])
    assert all(ok for q, ok in res if not q["synonym"])
    assert sum(ok for q, ok in res if q["synonym"]) <= 2  # DBF-1 baseline: synonyms mostly missed


def test_semantic_embedder_passes_all(tmp_path):
    assert all(ok for _, ok in _hits(tmp_path, semantic))
