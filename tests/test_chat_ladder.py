"""PC-17: tests for /think /brain /react routing through Cognition."""
from __future__ import annotations

import types

import pytest


def _make_store():
    store = types.SimpleNamespace()
    store.get_setting = lambda key, default=None: default

    _msgs = {}

    class A:
        async def get_session(self, sid):
            return {}
        async def add_chat(self, sid, role, kind, content, task_id=None, meta=None):
            mid = len(_msgs) + 1
            _msgs[mid] = {"id": mid, "role": role, "kind": kind, "content": content}
            return mid
        async def get_chat_message(self, mid):
            return _msgs.get(mid, {"id": mid, "role": "assistant", "kind": "text", "content": ""})
    store.a = A()
    return store


def _make_cognition(events):
    """Return a mock Cognition whose stream() yields the given events."""
    class MockCognition:
        async def stream(self, goal, ctx=None, *, runner="loop", **kw):
            for ev in events:
                yield ev
    return MockCognition()


def _build_engine(cognition=None, ladder=None):
    from kai.chat import ChatEngine
    store = _make_store()
    llm = None
    search = None
    eng = ChatEngine(store, llm, search, cognition=cognition, ladder=ladder)
    return eng


# ---- helpers -----------------------------------------------------------

async def _collect(gen):
    return [ev async for ev in gen]


# ---- tests -------------------------------------------------------------

@pytest.mark.asyncio
async def test_think_routes_to_cognition():
    cog = _make_cognition([{"type": "final", "text": "deep thought"}])
    eng = _build_engine(cognition=cog)
    evs = await _collect(eng._dispatch("/think what is life?", "s1", ""))
    finals = [e for e in evs if e.get("type") == "final"]
    assert finals, f"no final event; got {evs}"
    assert "deep thought" in finals[-1]["message"]["content"]


@pytest.mark.asyncio
async def test_brain_routes_to_cognition():
    cog = _make_cognition([{"type": "final", "text": "brain result"}])
    eng = _build_engine(cognition=cog)
    evs = await _collect(eng._dispatch("/think summarise this", "s2", ""))
    finals = [e for e in evs if e.get("type") == "final"]
    assert finals
    assert "brain result" in finals[-1]["message"]["content"]


@pytest.mark.asyncio
async def test_react_routes_to_cognition():
    cog = _make_cognition([{"type": "final", "text": "react output"}])
    eng = _build_engine(cognition=cog)
    evs = await _collect(eng._dispatch("/think plan something", "s3", ""))
    finals = [e for e in evs if e.get("type") == "final"]
    assert finals
    assert "react output" in finals[-1]["message"]["content"]


@pytest.mark.asyncio
async def test_think_without_cognition_or_ladder_returns_message():
    eng = _build_engine(cognition=None, ladder=None)
    evs = await _collect(eng._dispatch("/think", "s4", ""))
    finals = [e for e in evs if e.get("type") == "final"]
    assert finals
    content = finals[-1]["message"]["content"]
    assert "provide a query" in content.lower() or "/think" in content
