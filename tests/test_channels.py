import json

import httpx
import pytest

from kai.channels import CliAdapter, Router, TelegramAdapter
from kai.store import Store


def tg_client(updates, sent):
    def h(req):
        if req.url.path.endswith("/getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": updates})
        if req.url.path.endswith("/sendMessage"):
            sent.append(json.loads(req.content))
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


def upd(uid, chat, text):
    return {"update_id": uid, "message": {"chat": {"id": chat}, "from": {"id": chat}, "text": text}}


async def test_router_dispatches_by_channel():
    got = []
    r = Router({"cli": lambda s, t: got.append(("cli", s, t)), "telegram": lambda s, t: got.append(("tg", s, t))})
    await r.send("telegram", "42", "hi")
    await r.send("cli", "me", "yo")
    assert got == [("tg", "42", "hi"), ("cli", "me", "yo")]


async def test_router_unknown_channel_does_not_crash(tmp_path):
    await Router({}, fallback_log=tmp_path / "x.log").send("fax", "1", "t")
    assert "fax" in (tmp_path / "x.log").read_text(encoding="utf-8")


async def test_telegram_poll_creates_tasks_for_allowed_only(tmp_path):
    st = Store(tmp_path / "k.db")
    sent = []
    ad = TelegramAdapter("TOKEN", tg_client([upd(1, 42, "do x"), upd(2, 999, "hack")], sent),
                         allowed={"42"}, dropped_log=tmp_path / "d.log")
    n = await ad.poll(st)
    assert n == 1
    assert st.conn.execute("select channel,sender,message from task").fetchone()["sender"] == "42"
    assert "999" in (tmp_path / "d.log").read_text(encoding="utf-8")
    assert ad.offset == 3


async def test_telegram_send_and_token_not_in_body(tmp_path):
    sent = []
    ad = TelegramAdapter("TOKEN", tg_client([], sent), allowed=set(), dropped_log=tmp_path / "d.log")
    await ad.send("42", "hello")
    assert sent == [{"chat_id": "42", "text": "hello"}]


async def test_telegram_long_message_chunked(tmp_path):
    sent = []
    ad = TelegramAdapter("T", tg_client([], sent), allowed=set(), dropped_log=tmp_path / "d.log")
    await ad.send("1", "a" * 9000)
    assert len(sent) == 3 and all(len(m["text"]) <= 4096 for m in sent)


async def test_cli_adapter_submit_and_outbox(tmp_path):
    st = Store(tmp_path / "k.db")
    cli = CliAdapter(st, sender="me", outbox=tmp_path / "out.log")
    tid = cli.submit("build it")
    assert (await st.a.get_task(tid))["channel"] == "cli"
    await cli.send("me", "done!")
    assert "done!" in (tmp_path / "out.log").read_text(encoding="utf-8")


async def test_telegram_legacy_sync_client_still_works(tmp_path):
    seen = []

    def h(req):
        seen.append(req.url.path)
        return httpx.Response(200, json={"ok": True, "result": []})
    ad = TelegramAdapter("TOKEN", httpx.Client(transport=httpx.MockTransport(h)), {"1"}, tmp_path / "d.log")
    await ad.send("1", "hi")
    assert seen and seen[0].endswith("/sendMessage")


async def test_telegram_send_timeout_propagates_typed_httpx_error(tmp_path):

    def h(req):
        raise httpx.ReadTimeout("slow")
    ad = TelegramAdapter("TOKEN", httpx.AsyncClient(transport=httpx.MockTransport(h)), {"1"}, tmp_path / "d.log")
    with pytest.raises(httpx.TimeoutException):
        await ad.send("1", "hi")
