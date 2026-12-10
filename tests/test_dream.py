"""PC-18: DreamEngine.counterfactual_raw tests."""
from __future__ import annotations

import tempfile
from unittest.mock import AsyncMock, MagicMock

import pytest

from kai.dream import DreamEngine
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def _make_cortex(graph=None):
    class FakeCortex:
        def active_semantic_graph(self):
            return graph or []
    return FakeCortex()


def _make_llm(response):
    async def llm(role, prompt):
        return response
    return llm


def _make_engine(graph=None, llm_response='{"proposals": []}'):
    tmp = tempfile.mktemp(suffix=".db")
    st = Store(tmp)
    cortex = _make_cortex(graph)
    llm = _make_llm(llm_response)
    return DreamEngine(store=st, cortex=cortex, llm=llm, cards=None)


@pytest.mark.asyncio
async def test_counterfactual_raw_returns_proposals():
    llm_json = '{"proposals": [{"title": "Automate PR reviews", "hypothesis": "Save time", "impact": "High"}]}'
    graph = [{"subject": "user", "predicate": "uses", "object": "GitHub"}]
    eng = _make_engine(graph=graph, llm_response=llm_json)
    result = await eng.counterfactual_raw()
    assert isinstance(result, list)
    assert len(result) == 1
    assert result[0]["title"] == "Automate PR reviews"


@pytest.mark.asyncio
async def test_counterfactual_raw_empty_when_no_graph():
    eng = _make_engine(graph=[])
    result = await eng.counterfactual_raw()
    assert result == []


@pytest.mark.asyncio
async def test_dream_calls_merge_and_infer_and_survives_failure(tmp_path):
    st = Store(tmp_path / "test.db")
    cortex = MemoryCortex(st)
    audit = MagicMock()
    eng = DreamEngine(store=st, cortex=cortex, llm=MagicMock(), audit=audit)

    eng.merge_entities = MagicMock(return_value=3)
    eng.infer_relations = AsyncMock(return_value=2)

    rep = await eng.dream()
    assert rep.merged == 3
    assert rep.inferred == 2
    audit.record.assert_called_once()
    assert audit.record.call_args.kwargs["meta"]["merged"] == 3
    assert audit.record.call_args.kwargs["meta"]["inferred"] == 2

    # Verify failure survival: merge_entities raises, infer_relations succeeds
    eng.merge_entities = MagicMock(side_effect=RuntimeError("merge failure"))
    eng.infer_relations = AsyncMock(return_value=5)

    rep2 = await eng.dream()
    assert rep2.merged == 0
    assert rep2.inferred == 5

    # Verify failure survival: infer_relations raises, merge_entities succeeds
    eng.merge_entities = MagicMock(return_value=4)
    eng.infer_relations = AsyncMock(side_effect=ValueError("infer failure"))

    rep3 = await eng.dream()
    assert rep3.merged == 4
    assert rep3.inferred == 0
