import pytest
from fastapi.testclient import TestClient

from kai.gateway import create_app
from kai.store import Store


@pytest.fixture
def parts(tmp_path):
    st = Store(tmp_path / "k.db")
    log = tmp_path / "dropped.log"
    app = create_app(st, allowed={"telegram:42", "cli:me"}, dropped_log=log)
    return TestClient(app), st, log


def test_allowed_creates_task(parts):
    c, st, _ = parts
    r = c.post("/tasks", json={"channel": "telegram", "sender": "42", "message": "hi"})
    assert r.status_code == 202
    t = st.get_task(r.json()["id"])
    assert t["channel"] == "telegram" and t["status"] == "Queued"


def test_unknown_sender_dropped_and_logged(parts):
    c, st, log = parts
    r = c.post("/tasks", json={"channel": "telegram", "sender": "999", "message": "hack"})
    assert r.status_code == 403
    assert st.conn.execute("select count(*) from task").fetchone()[0] == 0
    assert "telegram:999" in log.read_text(encoding="utf-8")


def test_channel_scoped_allowlist(parts):
    c, _, _ = parts
    assert c.post("/tasks", json={"channel": "cli", "sender": "42", "message": "x"}).status_code == 403


def test_empty_message_rejected(parts):
    c, _, _ = parts
    assert c.post("/tasks", json={"channel": "cli", "sender": "me", "message": "  "}).status_code == 422


def test_get_and_list(parts):
    c, _, _ = parts
    tid = c.post("/tasks", json={"channel": "cli", "sender": "me", "message": "a"}).json()["id"]
    assert c.get(f"/tasks/{tid}").json()["message"] == "a"
    assert len(c.get("/tasks").json()) == 1
    assert c.get("/tasks?channel=telegram").json() == []
    assert c.get("/tasks/999").status_code == 404


def test_trace_endpoint(parts):
    c, st, _ = parts
    tid = c.post("/tasks", json={"channel": "cli", "sender": "me", "message": "a"}).json()["id"]
    st.add_trace(tid, "manager", thought="t")
    assert c.get(f"/tasks/{tid}/trace").json()[0]["thought"] == "t"
