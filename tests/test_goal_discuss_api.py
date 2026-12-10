"""POST /api/goals/{id}/discuss: a chat `goal-<id>` seeded once with the goal, milestones, progress and linked items (like a card's
Discuss). GET /api/goals/{id}/links also returns the goal's to-dos."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.automation.goals import Goals
from kai.automation.service import make_automation_api
from kai.automation.todo import Todo
from kai.errors import install_handlers
from kai.notes.store import NotesStore
from kai.store import Store


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    goals, todo = Goals(st), Todo(st)
    auto = SimpleNamespace(goals=goals, todo=todo)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_automation_api(auto))
    return st, goals, todo, TestClient(app)


def test_discuss_creates_a_seeded_chat_once(env):
    st, goals, todo, c = env
    g = goals.create("Run a 10k", outcome="Finish under an hour", milestones=["Run 3k", {"title": "Run 5k", "due": "2026-01-01"}])
    goals.set_milestone(g["milestones"][0]["id"], True)
    tid = st.create_task("web", "me", "find a training plan")
    goals.link(g["id"], "task", str(tid))
    nid = NotesStore(st).add_note("Buy running shoes")
    goals.link(g["id"], "note", nid)
    todo.add("Stretch daily", goal_id=g["id"])

    r = c.post(f"/api/goals/{g['id']}/discuss")
    assert r.status_code == 200 and r.json() == {"session_id": f"goal-{g['id']}"}
    msgs = st.get_chat(f"goal-{g['id']}")
    assert len(msgs) == 1 and msgs[0]["role"] == "assistant"
    body = msgs[0]["content"]
    for want in ("Run a 10k", "50% done", "Finish under an hour", "[x] Run 3k", "[ ] Run 5k (due 2026-01-01, overdue)",
                 "task: find a training plan", "note: Buy running shoes", "to-do: Stretch daily (open)"):
        assert want in body, want
    assert st.get_session(f"goal-{g['id']}")["title"] == "Run a 10k"

    c.post(f"/api/goals/{g['id']}/discuss")                  # reuse, no second seed
    assert len(st.get_chat(f"goal-{g['id']}")) == 1


def test_discuss_unknown_goal_is_404(env):
    *_, c = env
    assert c.post("/api/goals/999/discuss").status_code == 404


def test_links_include_the_goal_todos(env):
    st, goals, todo, c = env
    g = goals.create("Learn Rust")
    todo.add("Install rustup", goal_id=g["id"])
    todo.add("Unrelated")
    links = c.get(f"/api/goals/{g['id']}/links").json()
    assert [t["title"] for t in links["todos"]] == ["Install rustup"] and links["todos"][0]["done"] is False
