"""PD-52 / DB-P2: transcripts go through observe(); action items become PROPOSED cards, never tasks or goals."""
import json

import pytest
from fastapi import FastAPI, UploadFile  # noqa: F401
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.automation.todo import Todo
from kai.cards import CardStore
from kai.entities import EntityStore
from kai.errors import install_handlers
from kai.goal_tracker import GoalTracker
from kai.memory_cortex import MemoryCortex
from kai.observe import Observer
from kai.store import Store
from kai.transcripts import Transcripts, make_transcripts_api

TEXT = ("Meeting with Anita Sharma about the Meesho launch. Anita will send the pricing sheet by Friday. "
        "Ravi to review the contract. We agreed to meet again next week.")
ACTIONS = json.dumps({"actions": [{"title": "Send the pricing sheet", "owner": "Anita", "due": "Friday"},
                                  {"title": "Review the contract", "owner": "Ravi", "due": ""}]})


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    ob = Observer(st, MemoryCortex(st), EntityStore(st), ask=None)
    calls = []

    async def ask(kind, prompt):
        calls.append((kind, prompt))
        return ACTIONS

    cards = CardStore(st)

    class FakeSTT:
        async def transcribe(self, data, suffix=".webm", language=None):
            return {"text": TEXT, "language": "en", "duration": 12.5}
    return st, ob, cards, Transcripts(ob, cards, ask, FakeSTT()), calls


async def test_transcript_yields_proposals_and_no_auto_created_work(env):
    st, ob, cards, tr, calls = env
    out = await tr.import_text("Launch sync", TEXT, day="2026-10-07")
    assert out["status"] == "observed" and len(out["proposals"]) == 2
    cs = cards.list(day="2026-10-07", category="action")
    assert len(cs) == 2 and all(c["kind"] == "idea" for c in cs)
    assert "Send the pricing sheet" in cs[0]["title"] + cs[1]["title"] and "Anita" in " ".join(c["body"] for c in cs)
    assert st.conn.execute("select count(*) n from task").fetchone()["n"] == 0
    assert GoalTracker(st).list_goals() == [] and Todo(st).list() == []
    assert calls[0][0] == "transcript_actions"
    ep = st.conn.execute("select id from cortex_memory where kind='episodic'").fetchone()
    assert {e["name"] for e in ob.entities_of(ep["id"])} >= {"Anita Sharma", "Meesho"}


async def test_reimport_is_idempotent(env):
    st, ob, cards, tr, calls = env
    await tr.import_text("Launch sync", TEXT, day="2026-10-07")
    again = await tr.import_text("Launch sync", TEXT, day="2026-10-07")
    assert again["status"] == "duplicate" and again["proposals"] == []
    assert len(cards.list(day="2026-10-07", category="action")) == 2 and len(calls) == 1


async def test_sensitive_transcript_is_not_sent_or_stored(env):
    st, ob, cards, tr, calls = env
    out = await tr.import_text("Bank call", "my password is hunter2 and the otp is 123456, ask Anita to call back", day="2026-10-07")
    assert out["status"] == "skipped" and calls == [] and cards.list(category="action") == []


async def test_bad_model_output_gives_no_proposals_but_still_remembers(env):
    st, ob, cards, tr, _ = env
    tr.ask = lambda kind, prompt: "nope"
    out = await tr.import_text("Sync", TEXT, day="2026-10-07")
    assert out["status"] == "observed" and out["proposals"] == []


async def test_audio_is_transcribed_then_imported(env):
    st, ob, cards, tr, _ = env
    out = await tr.import_audio("standup.webm", b"fake-audio", day="2026-10-07")
    assert out["status"] == "observed" and len(out["proposals"]) == 2 and out["duration"] == 12.5


def test_api(env):
    st, ob, cards, tr, _ = env
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_transcripts_api(tr, Audit(st)))
    c = TestClient(app)
    r = c.post("/api/transcripts", json={"title": "Launch sync", "text": TEXT, "day": "2026-10-07"})
    assert r.status_code == 200 and len(r.json()["proposals"]) == 2
    assert c.post("/api/transcripts", json={"title": "x", "text": " "}).status_code in (400, 422)
