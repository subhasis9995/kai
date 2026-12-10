"""PD-20 / DB-L1: feedback capture."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.errors import install_handlers
from kai.feedback import FeedbackStore, make_feedback_api
from kai.store import Store


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    fb = FeedbackStore(st)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_feedback_api(fb, Audit(st), st))
    return TestClient(app), fb, st


def test_signal_stored_with_run_tier_tools(env):
    c, fb, _ = env
    r = c.post("/api/feedback", json={"target": "run", "id": "run-7", "signal": "down", "note": "wrong flight",
                                      "run_id": "run-7", "tier": "local", "tools": ["browser_goto", "mail_search"]})
    assert r.status_code == 200 and r.json()["signal"] == "down"
    row = fb.list()[0]
    assert (row["target"], row["ref"], row["run_id"], row["tier"], row["tools"], row["note"]) == \
        ("run", "run-7", "run-7", "local", ["browser_goto", "mail_search"], "wrong flight")


def test_answer_feedback_fills_tier_from_chat_meta(env):
    c, fb, st = env
    sid = st.create_session(title="t")
    mid = st.add_chat(sid, "assistant", "text", "hi", meta={"tier": "claude", "steps": ["a"]})
    c.post("/api/feedback", json={"target": "answer", "id": str(mid), "signal": "up"})
    assert fb.list()[0]["tier"] == "claude"


def test_bad_signal_and_target_rejected(env):
    c, fb, _ = env
    assert c.post("/api/feedback", json={"target": "run", "id": "1", "signal": "meh"}).status_code in (400, 422)
    assert c.post("/api/feedback", json={"target": "zzz", "id": "1", "signal": "up"}).status_code in (400, 422)
    assert fb.list() == []


def test_latest_signal_for_target_and_stats(env):
    c, fb, _ = env
    for s in ("up", "down"):
        c.post("/api/feedback", json={"target": "answer", "id": "5", "signal": s})
    c.post("/api/feedback", json={"target": "run", "id": "9", "signal": "up"})
    assert c.get("/api/feedback?target=answer&id=5").json()["signal"] == "down"
    assert fb.stats() == {"up": 2, "down": 1, "edit": 0, "wrong": 0, "total": 3}
