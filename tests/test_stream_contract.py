"""Contract tests for typed chat streaming (A-CH5).

Verifies that the /api/chat/sessions/{sid}/messages endpoint strictly emits
valid JSON-Lines adhering to the SCHEMA-stream specification:
- Every line is valid JSON.
- Order is preserved: first event is 'user', followed by 'status'/'delta', ending with 'final'.
- ChatMessage envelopes contain required fields: id, session, role, kind, content, ts.
- Idempotency re-send replays user and final events without duplicate compute.
- Stop/abort persists accumulated partial text with '(stopped)'.
"""
import json

import pytest
from fastapi.testclient import TestClient

from kai.__main__ import _build
from kai.config import Config
from kai.store import Store
from kai.webapp import build_web


class FakeReg:
    def __init__(self):
        self.v = {}

    def get(self, n):
        return self.v.get(n)

    def set(self, n, x):
        self.v[n] = x

    def delete(self, n):
        self.v.pop(n, None)


def setup_client(tmp_path):
    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    a, svc = build_web(cfg, st, lib, ap, registry=FakeReg())
    return TestClient(a), svc


def validate_message_schema(msg: dict):
    required = {"id", "session", "role", "kind", "content", "ts"}
    assert required.issubset(msg.keys()), f"Message missing required fields: {required - msg.keys()}"
    assert isinstance(msg["id"], int)
    assert isinstance(msg["session"], str)
    assert msg["role"] in ("user", "assistant", "system")
    assert isinstance(msg["content"], str)
    assert isinstance(msg["ts"], str)


def validate_event_schema(ev: dict):
    assert "type" in ev
    t = ev["type"]
    if t == "user":
        assert "message" in ev
        validate_message_schema(ev["message"])
        assert ev["message"]["role"] == "user"
    elif t == "status":
        assert "text" in ev and isinstance(ev["text"], str)
    elif t == "delta":
        assert "text" in ev and isinstance(ev["text"], str)
    elif t == "tool_start":
        assert "tool" in ev and "args" in ev
    elif t == "tool_result":
        assert "tool" in ev and "outcome" in ev
        assert ev["outcome"] in ("ok", "fail", "uncertain")
    elif t == "needs_you":
        assert "kind" in ev and "reason" in ev and "link" in ev
    elif t == "review":
        assert "review_id" in ev and "tool" in ev and "risk" in ev and "summary" in ev
    elif t == "error":
        assert "error" in ev
    elif t == "final":
        assert "message" in ev
        validate_message_schema(ev["message"])
        assert ev["message"]["role"] == "assistant"
    else:
        pytest.fail(f"Unknown stream event type: {t}")


def test_stream_contract_basic_turn(tmp_path):
    client, svc = setup_client(tmp_path)
    sid = client.post("/api/chat/sessions", json={"title": "Stream Test"}).json()["id"]

    res = client.post(
        f"/api/chat/sessions/{sid}/messages",
        json={"text": "Hello there", "client_id": "c1"},
    )
    assert res.status_code == 200
    assert "application/x-ndjson" in res.headers["content-type"]

    lines = [line.strip() for line in res.text.split("\n") if line.strip()]
    assert len(lines) >= 2, "Stream must yield at least user and final events"

    events = [json.loads(line) for line in lines]
    for ev in events:
        validate_event_schema(ev)

    assert events[0]["type"] == "user"
    assert events[0]["message"]["content"] == "Hello there"
    assert events[0]["message"]["client_id"] == "c1"

    assert events[-1]["type"] == "final"
    final_msg = events[-1]["message"]
    assert final_msg["role"] == "assistant"
    assert len(final_msg["content"]) > 0

    # Intermediate events must be delta or status
    for ev in events[1:-1]:
        assert ev["type"] in ("delta", "status")


def test_stream_contract_idempotent_replay(tmp_path):
    client, svc = setup_client(tmp_path)
    sid = client.post("/api/chat/sessions", json={}).json()["id"]

    # First send
    r1 = client.post(
        f"/api/chat/sessions/{sid}/messages",
        json={"text": "Explain quantum computing briefly", "client_id": "same-key-1"},
    )
    evs1 = [json.loads(line) for line in r1.text.splitlines() if line.strip()]
    user_id_1 = evs1[0]["message"]["id"]
    final_id_1 = evs1[-1]["message"]["id"]

    # Re-send with same client_id: should replay saved turn without running models again
    r2 = client.post(
        f"/api/chat/sessions/{sid}/messages",
        json={"text": "Explain quantum computing briefly", "client_id": "same-key-1"},
    )
    evs2 = [json.loads(line) for line in r2.text.splitlines() if line.strip()]
    for ev in evs2:
        validate_event_schema(ev)

    assert len(evs2) == 2
    assert evs2[0]["type"] == "user" and evs2[0]["message"]["id"] == user_id_1
    assert evs2[1]["type"] == "final" and evs2[1]["message"]["id"] == final_id_1


def test_stream_contract_card_command_events(tmp_path):
    client, svc = setup_client(tmp_path)
    sid = client.post("/api/chat/sessions", json={}).json()["id"]

    res = client.post(
        f"/api/chat/sessions/{sid}/messages",
        json={"text": "/goals", "client_id": "cmd-1"},
    )
    events = [json.loads(l) for l in res.text.splitlines() if l.strip()]
    for ev in events:
        validate_event_schema(ev)

    assert events[0]["type"] == "user"
    assert events[-1]["type"] == "final"


def test_stream_contract_generator_stop_saves_partial_reply(tmp_path):
    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    _, svc = build_web(cfg, st, lib, ap, registry=FakeReg())

    sid = st.create_session("Stop Test")
    gen = svc.chat.stream("Tell me a long story", sid, "stop-client-1")

    # Read until the first delta is yielded
    saw_delta = False
    for ev in gen:
        validate_event_schema(ev)
        if ev["type"] == "delta":
            saw_delta = True
            break
    assert saw_delta, "Should yield delta events"

    # Simulate client disconnect / Stop by closing generator
    gen.close()

    # Verify partial reply was saved with (stopped) marker
    messages = st.get_chat(sid)
    assistant_msgs = [m for m in messages if m["role"] == "assistant"]
    assert len(assistant_msgs) == 1
    assert "(stopped)" in assistant_msgs[0]["content"]


def test_stopping_a_tool_loop_answer_keeps_the_part_already_streamed(tmp_path):
    """Deterministic version of the test above for the tool-calling (Cognition) path, which streamed deltas but lost them on Stop."""
    import asyncio

    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    _, svc = build_web(cfg, st, lib, ap, registry=FakeReg())

    class FakeCognition:
        async def stream(self, goal, tracker=None, runner="loop", history=None):
            yield {"type": "delta", "text": "Once upon a time, "}
            yield {"type": "delta", "text": "there was a long story "}
            yield {"type": "delta", "text": "that never finished"}
            await asyncio.sleep(30)     # the user presses Stop before this ends

    svc.chat.cognition = FakeCognition()
    sid = st.create_session("Stop Test 2")

    async def go():
        gen = svc.chat._stream_cognition("tell me a story", sid, runner="loop")
        seen = []
        async for ev in gen:
            seen.append(ev)
            if len([e for e in seen if e["type"] == "delta"]) == 2:
                break
        await gen.aclose()                       # client disconnect / Stop
        return seen
    seen = asyncio.run(go())
    assert [e["text"] for e in seen if e["type"] == "delta"][:2] == ["Once upon a time, ", "there was a long story "]
    saved = [m for m in st.get_chat(sid) if m["role"] == "assistant"]
    assert len(saved) == 1 and "(stopped)" in saved[0]["content"]
    assert saved[0]["content"].startswith("Once upon a time, there was a long story")


def test_a_tool_loop_answer_that_finishes_is_saved_once_not_twice(tmp_path):
    import asyncio

    cfg = Config(home=tmp_path)
    st = Store(tmp_path / "k.db")
    lib, ap, _ = _build(cfg, st)
    _, svc = build_web(cfg, st, lib, ap, registry=FakeReg())

    class FakeCognition:
        async def stream(self, goal, tracker=None, runner="loop", history=None):
            yield {"type": "delta", "text": "Short answer."}
            yield {"type": "final", "text": "Short answer."}

    svc.chat.cognition = FakeCognition()
    sid = st.create_session("Done Test")

    async def go():
        return [ev async for ev in svc.chat._stream_cognition("hi", sid, runner="loop")]
    evs = asyncio.run(go())
    assert evs[-1]["type"] == "final"
    saved = [m for m in st.get_chat(sid) if m["role"] == "assistant"]
    assert len(saved) == 1 and "(stopped)" not in saved[0]["content"]


def test_stream_contract_validation_errors(tmp_path):
    client, svc = setup_client(tmp_path)
    sid = client.post("/api/chat/sessions", json={}).json()["id"]

    # Empty text fails with 400
    r = client.post(f"/api/chat/sessions/{sid}/messages", json={"text": "   "})
    assert r.status_code == 400

    # Nonexistent session fails with 404
    r = client.post("/api/chat/sessions/unknown-sid-999/messages", json={"text": "hi"})
    assert r.status_code == 404
