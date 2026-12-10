from kai.audit import Audit
from kai.notify import Notifier
from kai.store import Store


async def test_fanout_and_failure_isolation(tmp_path):
    au = Audit(Store(tmp_path / "d.db"))
    got = []

    def bad(n):
        raise RuntimeError("sink down")

    n = Notifier(au)
    n.add("toast", lambda m: got.append(("toast", m["title"])))
    n.add("bad", bad)
    n.add("card", lambda m: got.append(("card", m["title"])))
    res = await n.notify("Good morning", "hi", kind="greeting")
    assert res == {"toast": True, "bad": False, "card": True}
    assert got == [("toast", "Good morning"), ("card", "Good morning")]
    assert au.query(action="notify.send", outcome="fail")[0]["target"] == "bad"


async def test_no_sinks_is_ok(tmp_path):
    assert await Notifier(Audit(Store(tmp_path / "d.db"))).notify("t", "b") == {}


async def test_async_sink_and_cancellation(tmp_path):
    import asyncio

    import pytest
    n = Notifier(Audit(Store(tmp_path / "d.db")))
    got = []

    async def ok(msg):
        got.append(msg["title"])

    async def hang(msg):
        await asyncio.sleep(30)
    n.add("ok", ok)
    assert await n.notify("t", "b") == {"ok": True} and got == ["t"]
    n.add("hang", hang)
    t = asyncio.create_task(n.notify("t2", "b"))
    await asyncio.sleep(0.05)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
