"""API layer is async-native: httpx ASGITransport (single loop), SSE/NDJSON cancel-safety, no blocking on the loop."""
import asyncio

import httpx

from kai.chat_api import Send, make_chat_api
from kai.gateway import create_app
from kai.store import Store


class AsyncChat:
    def __init__(self):
        self.closed = False
        self.attachments = None

    async def stream(self, text, sid, client_id=None):
        try:
            for i in range(100):
                yield {"type": "delta", "text": str(i)}
                await asyncio.sleep(0)
        finally:
            self.closed = True

    async def sync_notices(self, sid):
        return None


class SyncChat:
    def __init__(self):
        self.closed = False
        self.attachments = None

    def stream(self, text, sid, client_id=None):
        try:
            for i in range(100):
                yield {"type": "delta", "text": str(i)}
        finally:
            self.closed = True

    def sync_notices(self, sid):
        return None


def _send_endpoint(router):
    return next(r.endpoint for r in router.routes if r.path.endswith("/sessions/{sid}/messages") and "POST" in r.methods)


async def _disconnect_after_one(chat, tmp_path):
    st = Store(tmp_path / "d.db")
    sid = await st.a.create_session("t")
    resp = await _send_endpoint(make_chat_api(st, chat))(sid, Send(text="hi"))
    it = resp.body_iterator
    first = await it.__anext__()
    assert first.startswith('{"type": "delta"')
    await it.aclose()          # what Starlette does when the client goes away: the detached turn must keep going
    for _ in range(200):
        if chat.closed:
            break
        await asyncio.sleep(0.01)


async def test_chat_turn_finishes_after_disconnect_async_engine(tmp_path):
    chat = AsyncChat()
    await _disconnect_after_one(chat, tmp_path)
    assert chat.closed


async def test_chat_turn_finishes_after_disconnect_sync_engine(tmp_path):
    chat = SyncChat()
    await _disconnect_after_one(chat, tmp_path)
    assert chat.closed


async def test_gateway_routes_over_asgi(tmp_path):
    st = Store(tmp_path / "d.db")
    app = create_app(st, {"cli:me"}, tmp_path / "dropped.log")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        ok = await c.post("/tasks", json={"channel": "cli", "sender": "me", "message": "do it"})
        assert ok.status_code == 202
        tid = ok.json()["id"]
        assert (await c.get(f"/tasks/{tid}")).json()["message"] == "do it"
        assert [t["id"] for t in (await c.get("/tasks", params={"channel": "cli"})).json()] == [tid]
        bad = await c.post("/tasks", json={"channel": "cli", "sender": "evil", "message": "x"})
        assert bad.status_code == 403
        assert "dropped cli:evil" in (tmp_path / "dropped.log").read_text()
        assert (await c.get("/tasks/999")).status_code == 404


async def test_threads_api_over_asgi(tmp_path):
    from kai.audit import Audit
    from kai.threads_api import make_threads_api
    st = Store(tmp_path / "d.db")
    app = create_app(st, set(), tmp_path / "d.log", extra=[make_threads_api(st, Audit(st))])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        main = (await c.post("/api/chat/main")).json()["id"]
        assert (await c.get("/api/chat/threads")).json()["main"] == main
        assert (await c.delete(f"/api/chat/sessions/{main}/permanent")).status_code == 400   # needs confirm
        assert (await c.get(f"/api/chat/sessions/{main}/export.md")).status_code == 200
        assert (await c.get("/api/chat/sessions/nope/search", params={"q": "x"})).status_code == 404


def test_handlers_are_coroutines():
    import inspect

    from kai.obs_api import make_obs_api
    r = make_obs_api(None, None, None, None, None)
    assert r.routes and all(inspect.iscoroutinefunction(x.endpoint) for x in r.routes)
