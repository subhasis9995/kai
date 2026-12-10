"""PD-10 / DB-M1: embedder tag = model:dim, degraded flag, lazy re-embed on tag change."""
import asyncio

from kai.memory import MemoryStore, default_embed
from kai.services import make_embed
from kai.skills import hash_embed
from kai.store import Store


class Prov:
    def __init__(self, fail=False):
        self.fail = fail

    async def embed(self, model, text):
        if self.fail:
            raise RuntimeError("down")
        return [1.0, 0.5, 0.25]


class MC:
    def __init__(self, fail=False):
        self.p = Prov(fail)

    def roles(self):
        return {"embeddings": {"provider": "ollama", "model": "nomic"}}

    def provider(self, name):
        return self.p


def test_default_tag_has_dim():
    tag, vec = default_embed("hello")
    assert tag == f"hash:{len(vec)}"


def test_model_tag_has_dim_and_not_degraded():
    emb = make_embed(MC())
    tag, vec = asyncio.run(emb.aembed("x"))
    assert tag == "ollama:nomic:3" and len(vec) == 3
    assert emb.meta()["degraded"] is False


def test_down_falls_back_and_flags_degraded():
    emb = make_embed(MC(fail=True))
    tag, vec = asyncio.run(emb.aembed("x"))
    assert tag.startswith("hash:") and vec == hash_embed("x")
    assert emb.meta()["degraded"] is True


def test_stale_rows_reembed_lazily(tmp_path):
    ms = MemoryStore(Store(tmp_path / "d.db"), embed=lambda t: ("a:1", [1.0]))
    mid = ms.add("User likes tea")
    ms.embed = lambda t: ("b:2", [1.0, 0.0])
    ms.similar("tea", min_sim=0)
    assert ms.get(mid)["emb_tag"] == "b:2"
