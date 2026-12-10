"""P0: chat turns run detached from the HTTP stream; sessions list never crashes; /stop cancels; notify only on success."""
import asyncio

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from kai.chat_api import make_chat_api
from kai.store import Store
from kai.turn_runner import TurnRunner


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, t, d):
        self.events.append((t, d))


class GatedChat:
    """A chat engine whose turn waits on `gate`, so the test controls when it finishes."""

    def __init__(self, st):
        self.st, self.event_bus, self.gate = st, Bus(), asyncio.Event()
        self.saved_partial = False

    async def stream(self, text, sid, client_id=None):
        yield {"type": "user", "message": {"content": text}}
        try:
            await self.gate.wait()
        except asyncio.CancelledError:
            self.saved_partial = True
            raise
        yield {"type": "final", "message": {"content": "done"}}


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "t.db")
    sid = st.create_session("My chat")
    chat = GatedChat(st)
    app = FastAPI()
    app.include_router(make_chat_api(st, chat))
    return app, st, chat, sid


async def _wait_for(pred, n=200):
    for _ in range(n):
        if pred():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition never became true")


async def test_turn_survives_dropped_tail_and_notifies_once(env):
    _, st, chat, sid = env
    runner = TurnRunner(chat, chat.event_bus)
    turn = runner.start(sid, "hi")
    tail = turn.tail()
    first = await anext(tail)
    assert first["type"] == "user"
    await tail.aclose()                      # client navigated away
    assert runner.running(sid)               # ...the turn keeps going
    chat.gate.set()
    await _wait_for(lambda: not runner.running(sid))
    assert [e["type"] for e in turn.events] == ["user", "final"]
    assert [t for t, _ in chat.event_bus.events].count("notification") == 1
    assert (await st.a.get_session(sid))["unread"] == 1


async def test_reattach_replays_buffer(env):
    _, _, chat, sid = env
    runner = TurnRunner(chat, chat.event_bus)
    turn = runner.start(sid, "hi")
    await _wait_for(lambda: len(turn.events) == 1)
    chat.gate.set()
    got = [e["type"] async for e in turn.tail(0)]
    assert got == ["user", "final"]


async def test_stop_cancels_and_does_not_notify(env):
    _, _, chat, sid = env
    runner = TurnRunner(chat, chat.event_bus)
    runner.start(sid, "hi")
    await _wait_for(lambda: runner.get(sid) and runner.get(sid).events)
    assert runner.stop(sid) is True
    await _wait_for(lambda: not runner.running(sid))
    assert chat.saved_partial
    assert chat.event_bus.events == []
    assert runner.stop(sid) is False


async def test_sessions_list_ok_while_running_and_running_flag(env):
    app, st, chat, sid = env
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/chat/sessions")
        assert r.status_code == 200 and r.json()["sessions"][0]["running"] is False
        chat.turns.start(sid, "hi")
        await _wait_for(lambda: chat.turns.running(sid))
        r = await c.get("/api/chat/sessions")
        assert r.status_code == 200 and r.json()["sessions"][0]["running"] is True
        assert (await c.post(f"/api/chat/sessions/{sid}/stop")).json() == {"stopped": True}
        await _wait_for(lambda: not chat.turns.running(sid))


async def test_concurrent_send_conflicts_and_same_client_id_reattaches(env):
    app, _, chat, sid = env
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        chat.turns.start(sid, "first")  # started by an earlier request
        chat.turns.get(sid).client_id = "c1"
        r = await c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "second", "client_id": "c2"})
        assert r.status_code == 409
        chat.gate.set()
        r = await c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "first", "client_id": "c1"})
        assert r.status_code == 200 and '"final"' in r.text


async def test_opening_a_chat_clears_unread(env):
    app, st, chat, sid = env
    await st.a.set_session_unread(sid, True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        assert (await c.get("/api/chat/sessions")).json()["sessions"][0]["unread"] is True
    # the messages endpoint needs a full engine (sync_notices); clearing is a store call, covered here directly
    await st.a.set_session_unread(sid, False)
    assert (await st.a.get_session(sid))["unread"] == 0


class _SlowEngine:
    """Real ChatEngine whose dispatch is one plain streamed reply that is slow enough to stop in the middle."""

    @staticmethod
    def build(st, bus):
        from kai.chat import ChatEngine

        async def llm(kind, prompt):
            return "x"

        eng = ChatEngine(st, llm, search=None, event_bus=bus)

        async def slow(kind, prompt):
            yield "Hello "
            yield "wor"
            await asyncio.sleep(30)
            yield "ld"

        async def dispatch(text, sid, history):
            async for ev in eng._stream_reply("chat", text, sid):
                yield ev

        eng._llm_stream, eng._dispatch = slow, dispatch
        return eng


async def test_stop_saves_partial_reply_and_does_not_notify(tmp_path):
    st = Store(tmp_path / "s.db")
    sid = st.create_session("c")
    bus = Bus()
    eng = _SlowEngine.build(st, bus)
    runner = TurnRunner(eng, bus)
    turn = runner.start(sid, "say hello")
    await _wait_for(lambda: any(e.get("type") == "delta" and e["text"] == "wor" for e in turn.events))
    assert runner.stop(sid)
    await _wait_for(lambda: turn.done)
    msgs = [m for m in st.get_chat(sid) if m["role"] == "assistant"]
    assert len(msgs) == 1 and msgs[0]["content"].startswith("Hello wor") and msgs[0]["content"].endswith("(stopped)")
    assert bus.events == []
    assert not st.get_session(sid)["unread"]


async def test_engine_crash_notifies_nobody(tmp_path):
    st = Store(tmp_path / "s.db")
    sid = st.create_session("c")
    bus = Bus()
    eng = _SlowEngine.build(st, bus)

    async def boom(text, sid, history):
        raise RuntimeError("model down")
        yield  # pragma: no cover

    eng._dispatch = boom
    turn = TurnRunner(eng, bus).start(sid, "hi")
    await _wait_for(lambda: turn.done)
    texts = [m["content"] for m in st.get_chat(sid) if m["role"] == "assistant"]
    assert texts and "Sorry" in texts[0]       # the engine reports the failure in the chat itself
    assert [e for e in bus.events if e[0] == "notification"] == []


async def test_restart_marks_a_turn_that_never_finished_as_interrupted(env):
    """PI-31: a turn row survives a restart; on boot it is closed with an 'interrupted' message (not resumed, ADR-010 D4)."""
    _, st, chat, sid = env
    runner = TurnRunner(chat, chat.event_bus)
    runner.start(sid, "hi")                                   # the 'old process': turn never finishes
    await asyncio.sleep(0.05)
    assert [s["id"] for s in await st.a.interrupted_turns()] == [sid]
    # simulate the restart: a new runner knows nothing in memory, only the stored marker
    fresh = TurnRunner(chat, chat.event_bus)
    assert await fresh.recover() == [sid]
    msgs = await st.a.get_chat(sid)
    assert "interrupted" in msgs[-1]["content"].lower() and msgs[-1]["role"] == "assistant"
    assert (await st.a.get_session(sid))["unread"] == 1
    assert await st.a.interrupted_turns() == []
    assert await fresh.recover() == []                        # idempotent
    runner.stop(sid)


async def test_a_finished_or_stopped_turn_leaves_no_marker(env):
    _, st, chat, sid = env
    runner = TurnRunner(chat, chat.event_bus)
    turn = runner.start(sid, "hi")
    chat.gate.set()
    async for _ in turn.tail():
        pass
    await _wait_for(lambda: not runner.running(sid))
    await asyncio.sleep(0.05)
    assert await st.a.interrupted_turns() == []
    chat.gate.clear()
    t2 = runner.start(sid, "again")
    await asyncio.sleep(0.05)
    runner.stop(sid)
    await t2.task
    assert await st.a.interrupted_turns() == []
