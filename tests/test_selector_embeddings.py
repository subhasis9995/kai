import threading

import pytest

from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Capability, Catalog
from kai.onebrain.request import Request
from kai.onebrain.selector import Selector


class FakeEmbedder:
    def __init__(self, tag="real-tag"):
        self.tag = tag
        self.sync_calls = []
        self.async_calls = []

    def __call__(self, text):
        self.sync_calls.append((threading.current_thread().name, text))
        return self.tag, [0.5, 0.5, 0.5]

    async def aembed(self, text):
        self.async_calls.append((threading.current_thread().name, text))
        if "finance" in text:
            return self.tag, [1.0, 0.0, 0.0]
        return self.tag, [0.0, 1.0, 0.0]


@pytest.mark.asyncio
async def test_selector_meaning_term_added_with_qv_and_omitted_without():
    cat = Catalog([
        Capability("finance_tool", "Manage accounts and stocks", description="financial assets"),
        Capability("general_tool", "Do other things", description="misc utilities"),
    ])
    embedder = FakeEmbedder()
    sel = Selector(cat, embed=embedder)

    # Warm capabilities
    await sel.warm(embedder.aembed)
    assert sel._tag == "real-tag"
    assert ("real-tag", "finance_tool") in sel._vec

    # Without qv: no meaning why term
    res_no_qv = sel.select("finance assets")
    pick_fin = next(p for p in res_no_qv.picks if p.name == "finance_tool")
    assert "meaning" not in pick_fin.why

    # With qv: meaning term added
    res_qv = sel.select("finance assets", qv=("real-tag", [1.0, 0.0, 0.0]))
    pick_fin_qv = next(p for p in res_qv.picks if p.name == "finance_tool")
    assert "meaning" in pick_fin_qv.why
    assert pick_fin_qv.score > pick_fin.score


@pytest.mark.asyncio
async def test_decide_never_calls_sync_embed_on_the_loop():
    cat = Catalog([
        Capability("finance_tool", "Manage accounts and stocks", description="financial assets"),
    ])

    class AssertingEmbedder:
        def __init__(self):
            self.tag = "embed-tag"

        def __call__(self, text):
            # Assert that sync embed is NEVER called on the main/event loop thread
            raise AssertionError("Sync embed must not be called during decide!")

        async def aembed(self, text):
            return self.tag, [0.5, 0.5, 0.5]

    emb = AssertingEmbedder()
    brain = Brain(llm=None, catalog=cat, embed=emb)
    # Mock understand to return a simple object
    async def fake_understand(*args, **kwargs):
        class U:
            query = "check stocks"
            intent = "action"
            use = "finance_tool"
            source = "model"
            live = False
            multi = False
        return U()
    brain.understand = fake_understand

    # Run decide; it must use aembed and not trigger sync embed assertion
    d = await brain.decide(Request("check stocks"))
    assert d is not None
