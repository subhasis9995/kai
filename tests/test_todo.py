"""Tests for the real to-do list (C-U4, PC-39): a `todo` table distinct from orchestrator Tasks, with
`todo_add`/`todo_list`/`todo_done`/`todo_remove` tools and REST routes."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.automation.bus import AutoBus
from kai.automation.goals import Goals
from kai.automation.ideas import Ideas
from kai.automation.inbox import Inbox
from kai.automation.routines import Routines
from kai.automation.service import make_automation_api, register_automation_tools
from kai.automation.todo import Todo
from kai.automation.watches import Watches
from kai.errors import NotFound, Validation, install_handlers
from kai.hands import build_hands
from kai.policy import Ctx
from kai.store import Store
from kai.vault import MemoryBackend


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "todo.db")


@pytest.fixture
def audit(st):
    return Audit(st)


# ---------------------------------------------------------------- Todo class CRUD
def test_todo_crud_round_trip(st, audit):
    todo = Todo(st, audit)
    t = todo.add("Write PC-39 report", due="2026-10-01", source="chat")
    assert t["title"] == "Write PC-39 report" and t["due"] == "2026-10-01" and t["source"] == "chat"
    assert t["done"] is False and t["done_at"] is None

    assert [x["id"] for x in todo.list()] == [t["id"]]
    assert [x["id"] for x in todo.list(done=False)] == [t["id"]]
    assert todo.list(done=True) == []

    d = todo.done(t["id"])
    assert d["done"] is True and d["done_at"]
    assert [x["id"] for x in todo.list(done=True)] == [t["id"]]
    assert todo.list(done=False) == []

    todo.remove(t["id"])
    assert todo.list() == []


def test_todo_done_is_idempotent(st, audit):
    todo = Todo(st, audit)
    t = todo.add("Ship it")
    first = todo.done(t["id"])
    second = todo.done(t["id"])
    assert first["done"] and second["done"]
    assert first["done_at"] == second["done_at"]   # calling done() twice does not touch done_at again


def test_todo_remove_missing_raises_not_found(st, audit):
    todo = Todo(st, audit)
    with pytest.raises(NotFound):
        todo.remove(999)


def test_todo_add_requires_a_title(st, audit):
    todo = Todo(st, audit)
    with pytest.raises(Validation):
        todo.add("   ")


def test_todo_can_link_to_a_goal(st, audit):
    goals = Goals(st, audit=audit)
    todo = Todo(st, audit)
    g = goals.create("Learn piano")
    t = todo.add("Practice scales", goal_id=g["id"])
    assert t["goal_id"] == g["id"]


# ---------------------------------------------------------------- tools, registered and executed
@pytest.fixture
def tool_env(st, audit, tmp_path):
    hands = build_hands(st, audit, tmp_path / "vault.json")
    hands.vault.b = MemoryBackend()
    reg = hands.registry
    goals = Goals(st, audit=audit)
    watches = Watches(st, audit=audit)
    ideas = Ideas(st, [], {}, audit)
    bus = AutoBus(st, audit)
    inbox = Inbox(st, None)
    routines = Routines(st, reg, hands.executor, bus, inbox, profile_tz=lambda: "UTC", audit=audit)
    todo = Todo(st, audit)
    register_automation_tools(reg, goals, watches, ideas, routines, todo, lambda q: "")
    return SimpleNamespace(hands=hands, todo=todo)


def test_todo_tools_registered_at_the_right_risk_tiers(tool_env):
    reg = tool_env.hands.registry
    assert reg.get("todo_add").risk.name == "WRITE_LOCAL"
    assert reg.get("todo_list").risk.name == "READ"
    assert reg.get("todo_done").risk.name == "WRITE_LOCAL"
    assert reg.get("todo_remove").risk.name == "WRITE_LOCAL"


def test_todo_tools_run_through_the_executor(tool_env):
    ex = tool_env.hands.executor
    added = ex.execute("todo_add", {"title": "Buy milk", "due": "2026-10-05"}, Ctx())
    assert added.ok and "Buy milk" in str(added.value)
    tid = tool_env.todo.list()[0]["id"]

    listed = ex.execute("todo_list", {}, Ctx())
    assert listed.ok and "Buy milk" in listed.value

    done = ex.execute("todo_done", {"todo_id": tid}, Ctx())
    assert done.ok and "marked done" in str(done.value)
    assert tool_env.todo.list(done=True)[0]["id"] == tid

    removed = ex.execute("todo_remove", {"todo_id": tid}, Ctx())
    assert removed.ok and "removed" in str(removed.value)
    assert tool_env.todo.list() == []

    bad = ex.execute("todo_remove", {"todo_id": tid}, Ctx())
    assert bad.status == "error" and bad.error_code == "NOT_FOUND"


# ---------------------------------------------------------------- REST routes
def _client(a):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_automation_api(a))
    return TestClient(app)


def test_todo_rest_routes_round_trip(st, audit):
    todo = Todo(st, audit)
    c = _client(SimpleNamespace(todo=todo))

    created = c.post("/api/todo", json={"title": "Ship PC-39", "due": "2026-09-30"}).json()
    assert created["title"] == "Ship PC-39" and created["done"] is False

    listed = c.get("/api/todo").json()["todo"]
    assert len(listed) == 1 and listed[0]["id"] == created["id"]

    done = c.post(f"/api/todo/{created['id']}/done").json()
    assert done["done"] is True

    assert [t["id"] for t in c.get("/api/todo?done=true").json()["todo"]] == [created["id"]]
    assert c.get("/api/todo?done=false").json()["todo"] == []

    assert c.delete(f"/api/todo/{created['id']}").json()["deleted"] == created["id"]
    assert c.get("/api/todo").json()["todo"] == []
    assert c.get(f"/api/todo/{created['id']}/done").status_code in (404, 405)   # GET is not a route


def test_todo_rest_validates_and_404s(st, audit):
    todo = Todo(st, audit)
    c = _client(SimpleNamespace(todo=todo))
    assert c.post("/api/todo", json={"title": ""}).status_code == 400
    assert c.delete("/api/todo/999").status_code == 404
