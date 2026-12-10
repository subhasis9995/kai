import json

import pytest
from fastapi.testclient import TestClient

from kai.approvals import Approvals
from kai.chat import ChatEngine
from kai.gateway import create_app
from kai.skills import SkillLibrary
from kai.store import Store


class LLM:
    def __call__(self, kind, prompt):
        return '{"intent":"chat"}' if kind == "route" else "reply text"

    def stream(self, kind, prompt):
        yield "reply "
        yield "text"


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "k.db")
    lib = SkillLibrary(tmp_path)
    eng = ChatEngine(st, LLM(), lambda q: [])
    app = create_app(st, {"cli:me"}, tmp_path / "d.log", skills=lib, approvals=Approvals(st, lib), chat=eng)
    return TestClient(app), st, eng


def send(c, sid, text, client_id=None):
    body = {"text": text}
    if client_id:
        body["client_id"] = client_id
    r = c.post(f"/api/chat/sessions/{sid}/messages", json=body)
    assert r.status_code == 200, r.text
    return [json.loads(line) for line in r.text.splitlines() if line.strip()]


def test_session_crud(env):
    c, st, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    assert [s["id"] for s in c.get("/api/chat/sessions").json()["sessions"]] == [sid]
    assert c.patch(f"/api/chat/sessions/{sid}", json={"title": "Renamed"}).status_code == 200
    assert c.get("/api/chat/sessions").json()["sessions"][0]["title"] == "Renamed"
    assert c.delete(f"/api/chat/sessions/{sid}").status_code == 204
    assert c.get("/api/chat/sessions").json()["sessions"] == []


def test_send_streams_ndjson_events(env):
    c, _, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    ev = send(c, sid, "hello", "c1")
    assert [e["type"] for e in ev] == ["user", "delta", "delta", "final"]
    assert ev[-1]["message"]["content"] == "reply text"


def test_response_is_ndjson_and_unbuffered(env):
    c, _, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    r = c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "x"})
    assert r.headers["content-type"].startswith("application/x-ndjson")
    assert r.headers.get("cache-control") == "no-cache"


def test_duplicate_client_id_does_not_duplicate(env):
    c, st, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    a = send(c, sid, "hello", "same")
    b = send(c, sid, "hello", "same")
    assert a[-1]["message"]["id"] == b[-1]["message"]["id"]
    assert len(c.get(f"/api/chat/sessions/{sid}/messages").json()["messages"]) == 2


def test_history_persists_and_after_param(env):
    c, _, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    send(c, sid, "one")
    data = c.get(f"/api/chat/sessions/{sid}/messages").json()
    assert [m["role"] for m in data["messages"]] == ["user", "assistant"]
    assert data["session"]["title"] == "one"
    last_id = data["messages"][-1]["id"]
    send(c, sid, "two")
    newer = c.get(f"/api/chat/sessions/{sid}/messages", params={"after": last_id}).json()["messages"]
    assert [m["content"] for m in newer][0] == "two"


def test_validation_and_404(env):
    c, _, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    assert c.post(f"/api/chat/sessions/{sid}/messages", json={"text": "   "}).status_code == 400
    assert c.post("/api/chat/sessions/nope/messages", json={"text": "hi"}).status_code == 404
    assert c.get("/api/chat/sessions/nope/messages").status_code == 404
    assert c.patch("/api/chat/sessions/nope", json={"title": "x"}).status_code == 404


def test_task_command_and_live_task_snapshot(env):
    c, st, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    ev = send(c, sid, "/task build a thing")
    assert c.post(f"/api/chat/messages/{ev[-1]['message']['id']}/start").json() == {"task_id": 1}
    data = c.get(f"/api/chat/sessions/{sid}/messages").json()
    snap = data["tasks"]["1"]
    assert snap["status"] == "Queued" and snap["message"] == "build a thing" and snap["total_steps"] == 0
    for s in ("Planning", "Running", "Review", "Done"):
        st.transition(1, s)
    st.set_result(1, "shipped")
    data = c.get(f"/api/chat/sessions/{sid}/messages").json()
    assert data["tasks"]["1"]["status"] == "Done" and data["tasks"]["1"]["result"] == "shipped"
    assert any("finished" in m["content"].lower() for m in data["messages"])  # notice appended once
    again = c.get(f"/api/chat/sessions/{sid}/messages").json()
    assert sum("finished" in m["content"].lower() for m in again["messages"]) == 1


def test_status_question_in_chat(env):
    c, _, _ = env
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    ev = send(c, sid, "/task build a thing")
    c.post(f"/api/chat/messages/{ev[-1]['message']['id']}/start")
    ev = send(c, sid, "what is the status of #1?")
    assert ev[-1]["message"]["kind"] == "task" and ev[-1]["message"]["task_id"] == 1


def test_confirm_proposal(env):
    c, st, eng = env
    eng.llm = type("L", (), {"__call__": lambda self, k, p: '{"intent":"task"}'})()
    sid = c.post("/api/chat/sessions", json={}).json()["id"]
    ev = send(c, sid, "please add dark mode")
    mid = ev[-1]["message"]["id"]
    assert ev[-1]["message"]["kind"] == "proposal"
    r = c.post(f"/api/chat/messages/{mid}/confirm")
    assert r.status_code == 200 and r.json()["task_id"] == 1
    assert c.post("/api/chat/messages/999/confirm").status_code == 400


def test_task_session_endpoint_and_context(env):
    c, st, _ = env
    tid = st.create_task("web", "me", "special job")
    sid = c.post(f"/api/chat/task-session/{tid}").json()["id"]
    assert sid == f"task-{tid}"
    assert c.post(f"/api/chat/task-session/{tid}").json()["id"] == sid
    assert c.post("/api/chat/task-session/999").status_code == 404
    ev = send(c, sid, "what is going on?")
    assert ev[-1]["type"] == "final"
    assert sid not in [s["id"] for s in c.get("/api/chat/sessions").json()["sessions"]]
