"""The Threads page's HTTP surface (PTR-27)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import install_handlers
from kai.store import Store
from kai.threads.api import make_thread_api
from kai.threads.proposals import Proposals
from kai.threads.store import ThreadStore
from kai.threads.triage import Triager


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    ts = ThreadStore(st, Audit(st))
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_thread_api(ts, make_session=lambda title: st.create_session(title), triager=Triager(ts), proposals=Proposals(ts)))
    return TestClient(app), ts


def test_capture_list_detail_and_counts(env):
    c, ts = env
    t = c.post("/api/threads", json={"text": "Learn Rust https://doc.rust-lang.org"}).json()
    assert t["ref"] == "T-1" and t["stage"] == "captured" and t["type"] == "thread"
    g = c.post("/api/threads", json={"text": "Run a marathon", "pursue": True}).json()
    assert g["stage"] == "pursued"
    lst = c.get("/api/threads").json()
    assert [x["ref"] for x in lst["threads"]] == ["T-2", "T-1"] and lst["counts"]["stage"]["pursued"] == 1
    assert [x["ref"] for x in c.get("/api/threads", params={"query": "rust"}).json()["threads"]] == ["T-1"]
    d = c.get("/api/threads/T-1").json()
    assert d["thread"]["title"].startswith("Learn Rust") and d["note"]["urls"] == ["https://doc.rust-lang.org"]
    assert d["entries"][0]["kind"] == "capture" and d["chain"]["ok"] is True
    assert c.post("/api/threads", json={"text": "   "}).status_code in (400, 422)


def test_state_buttons_patch_and_errors(env):
    c, ts = env
    c.post("/api/threads", json={"text": "Learn Rust"})
    assert c.post("/api/threads/T-1/state", json={"action": "pursue"}).json()["stage"] == "pursued"
    assert c.post("/api/threads/T-1/state", json={"action": "park"}).json()["state"] == "parked"
    assert c.post("/api/threads/T-1/state", json={"action": "unpark"}).json()["state"] == "open"
    assert c.patch("/api/threads/T-1", json={"title": "Learn Rust well"}).json()["title"] == "Learn Rust well"
    assert c.post("/api/threads/T-1/state", json={"action": "teleport"}).status_code == 400
    assert c.get("/api/threads/T-99").status_code == 404
    done = c.post("/api/threads/T-1/state", json={"action": "resolve", "resolution": "kept"}).json()
    assert done["state"] == "resolved" and done["resolution"] == "kept"
    assert c.get("/api/threads").json()["threads"] == [] and len(c.get("/api/threads", params={"include_resolved": True}).json()["threads"]) == 1


def test_answer_an_ask_and_discuss_in_chat_reuses_the_owner_chat(env):
    c, ts = env
    c.post("/api/threads", json={"text": "Learn Rust", "pursue": True})
    ask = ts.mandate.ask("T-1", "Which book?", options=["Book", "Rustlings"])
    assert c.get("/api/threads").json()["threads"][0]["ask"]["question"] == "Which book?"
    after = c.post("/api/threads/T-1/answer", json={"ask_id": ask["id"], "answer": "Rustlings"}).json()
    assert after["ask"] is None
    first = c.post("/api/threads/T-1/chat").json()
    again = c.post("/api/threads/T-1/chat").json()
    assert first["created"] is True and again == {"session_id": first["session_id"], "created": False}
    assert c.get("/api/threads/T-1").json()["conversations"][0]["role"] == "owner"


def test_pursue_draft_confirm_done_question_export_erase_and_proposals(env):
    c, ts = env
    c.post("/api/threads", json={"text": "Learn async Rust"})
    d = c.get("/api/threads/T-1/pursue-draft").json()
    assert d["autonomy"] == 2 and c.get("/api/threads/T-1").json()["thread"]["stage"] == "captured"
    d["why"] = "systems job"
    assert c.post("/api/threads/T-1/pursue", json=d).json()["stage"] == "pursued"
    assert c.get("/api/threads/T-1").json()["mandate"]["steps"]
    ask = c.post("/api/threads/T-1/propose-done").json()["ask"]
    assert "Is this done?" in ask["question"]
    assert c.post("/api/threads/T-1/propose-done").status_code == 400
    c.post("/api/threads/T-1/answer", json={"ask_id": ask["id"], "answer": "Yes, it is done"})
    assert c.get("/api/threads/T-1").json()["thread"]["resolution"] == "done"
    assert "Learn async Rust" in c.get("/api/threads/T-1/export").json()["content"]
    first = next(e for e in c.get("/api/threads/T-1").json()["entries"] if e["kind"] == "capture")
    assert c.delete(f"/api/threads/T-1/entries/{first['id']}").json() == {"ok": True}
    assert c.get("/api/threads/T-1").json()["chain"]["ok"] is True
    for title in ("Rust ownership notes", "Rust async notes", "Rust tokio notes"):
        c.post("/api/threads", json={"text": title})
    assert len(c.post("/api/threads/proposals/run").json()["made"]) == 1
    [p] = c.get("/api/threads/proposals/open").json()["proposals"]
    assert c.post(f"/api/threads/proposals/{p['id']}/decline").json()["state"] == "declined"
    assert c.get("/api/threads/proposals/open").json()["proposals"] == []
