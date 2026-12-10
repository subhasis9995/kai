from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import install_handlers
from kai.notify import Notifier, Outbox, make_outbox_api
from kai.store import Store


def test_outbox_sink_queues_and_delivers_once(tmp_path):
    st = Store(tmp_path / "d.db")
    ob = Outbox(st)
    n = Notifier(Audit(st))
    n.add("outbox", ob.sink)
    n.notify("Good morning", "Have a great day", kind="greeting")
    n.notify("Second", "x")
    got = ob.pending()
    assert [g["title"] for g in got] == ["Good morning", "Second"] and got[0]["kind"] == "greeting"
    assert ob.pending() == []  # delivered exactly once


def test_outbox_caps_backlog(tmp_path):
    st = Store(tmp_path / "d.db")
    ob = Outbox(st, keep=5)
    for i in range(20):
        ob.sink({"title": f"t{i}", "body": "b", "kind": "info"})
    assert [g["title"] for g in ob.pending()] == [f"t{i}" for i in range(15, 20)]


def test_body_truncated(tmp_path):
    ob = Outbox(Store(tmp_path / "d.db"))
    ob.sink({"title": "t" * 500, "body": "b" * 5000, "kind": "info"})
    g = ob.pending()[0]
    assert len(g["title"]) <= 120 and len(g["body"]) <= 400


def test_mute_and_api(tmp_path):
    st = Store(tmp_path / "d.db")
    ob = Outbox(st)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_outbox_api(ob, st))
    c = TestClient(app)
    ob.sink({"title": "hello", "body": "b", "kind": "info"})
    assert [x["title"] for x in c.get("/api/notify/pending").json()["items"]] == ["hello"]
    assert c.get("/api/notify/pending").json()["items"] == []
    assert c.put("/api/notify/mute", json={"value": True}).json()["muted"] is True
    ob.sink({"title": "quiet", "body": "b", "kind": "info"})
    assert c.get("/api/notify/pending").json()["items"] == []  # muted: nothing to toast
    assert c.put("/api/notify/mute", json={"value": False}).json()["muted"] is False
