"""Contract tests: live endpoints must satisfy the pydantic models that the UI's TypeScript types are generated from."""
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from kai import schemas as S
from test_webapp import client

ROOT = Path(__file__).resolve().parents[1]


def ok(model, payload):
    return TypeAdapter(model).validate_python(payload)


@pytest.fixture
def env(tmp_path):
    c, svc = client(tmp_path)
    svc.cards.add("2026-09-25", "news", "Story", "Body", category="politics", sources=[{"n": 1, "title": "t", "url": "https://u", "source": "S"}])
    svc.memory.add("User likes chai", "preference")
    sid = svc.st.create_session(title="Chat")
    svc.st.add_chat(sid, "user", "text", "hello")
    svc.st.add_chat(sid, "assistant", "text", "hi", meta={"tier": "local", "sources": [], "steps": ["a"], "notes": [], "ext_tokens": 0, "local_tokens": 5})
    tid = svc.st.create_task("web", "me", "write hello.py")
    svc.st.add_trace(tid, "manager", thought="plan")
    svc.st.add_chat(sid, "assistant", "task", "x", task_id=tid)
    svc.ledger.record("ollama", "m", "chat", 5, 5, external=False, feature="chat")
    svc.audit.record("user", "x.y", "t", meta={"n": 1})
    return c, svc, sid, tid


def test_cards_days_jobs_meter_usage_audit(env):
    c, svc, sid, tid = env
    ok(S.CardsResponse, c.get("/api/cards?day=2026-09-25").json())
    ok(S.CardsResponse, c.get("/api/cards").json())
    ok(S.DaysResponse, c.get("/api/cards/days").json())
    ok(S.JobsResponse, c.get("/api/jobs").json())
    ok(S.Meter, c.get("/api/usage/meter").json())
    ok(S.UsageResponse, c.get("/api/usage").json())
    ok(S.AuditResponse, c.get("/api/audit").json())


def test_memory_profile_style_search(env):
    c, svc, sid, tid = env
    ok(S.MemoryList, c.get("/api/memory").json())
    ok(S.StyleInfo, c.get("/api/memory/style").json())
    ok(S.Profile, c.get("/api/profile").json())
    ok(S.ProfileOptions, c.get("/api/profile/options").json())
    ok(S.SearchResults, c.get("/api/search?q=hello").json())


def test_chat_and_tasks(env):
    c, svc, sid, tid = env
    ok(S.ChatSessions, c.get("/api/chat/sessions").json())
    d = ok(S.ChatMessages, c.get(f"/api/chat/sessions/{sid}/messages").json())
    assert any(m.meta and m.meta.tier == "local" for m in d.messages) and str(tid) in d.tasks
    ok(S.Task, c.get(f"/tasks/{tid}").json())
    for t in c.get(f"/tasks/{tid}/trace").json():
        ok(S.TraceStep, t)


def test_health_voice_autostart_and_errors(env):
    c, svc, sid, tid = env
    ok(S.Health, c.get("/api/health").json())
    ok(S.VoiceStatus, c.get("/api/voice/status").json())
    ok(S.AutostartStatus, c.get("/api/autostart").json())
    e = c.get("/api/chat/sessions/nope/messages")
    assert e.status_code == 404  # HTTPException keeps FastAPI's detail shape
    bad = c.put("/api/profile", json={"languages": ["hi"]})
    ok(S.ErrorEnvelope, bad.json())


def test_generated_typescript_is_current():
    r = subprocess.run([sys.executable, str(ROOT / "src" / "tools" / "gen_types.py"), "--check"], capture_output=True)
    assert r.returncode == 0, "run: .venv\\Scripts\\python tools\\gen_types.py"


def test_feedback_record_contract(env):
    c, svc, sid, tid = env
    r = c.post("/api/feedback", json={"target": "run", "id": "1", "signal": "up", "tools": ["a"]})
    assert r.status_code == 200
    ok(S.FeedbackRecord, r.json())
