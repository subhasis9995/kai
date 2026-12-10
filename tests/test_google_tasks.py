"""PC-40 / C-U5: the Google Tasks provider and its two-way last-write-wins sync with the local `todo` table."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.automation.service import build_automation, make_automation_api
from kai.errors import AuthRequired, install_handlers
from kai.google.fakeserver import FakeGoogle
from kai.google.oauth import SCOPES
from kai.google.service import build_google, make_google_api
from kai.google.tasks import sync_todo_google
from kai.hands import build_hands
from kai.store import Store
from kai.vault import MemoryBackend

CLIENT = "1234-abc.apps.googleusercontent.com"


@pytest.fixture(scope="module")
def fake():
    f = FakeGoogle("me@example.com")
    yield f
    f.stop()


@pytest.fixture
def env(tmp_path, fake):
    fake.messages.clear(); fake.sent.clear(); fake.events.clear(); fake.tasks.clear(); fake.valid_access.clear()
    fake.granted = set(SCOPES.values()); fake.refresh_ok = True; fake.fail_next = []; fake.log = []
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    hands = build_hands(st, audit, tmp_path / "v.json")
    hands.vault.b = MemoryBackend()
    svc = SimpleNamespace(cfg=SimpleNamespace(home=tmp_path), st=st, audit=audit, hands=hands, computer=None,
                          bus=None, notifier=None,
                          profile=SimpleNamespace(get=lambda: SimpleNamespace(timezone="Asia/Kolkata", country="India")),
                          llm=None, goals=None, finance=None, documents=None)
    svc.google = build_google(svc, endpoints=fake.endpoints())
    svc.google.auth.set_client(CLIENT)
    svc.auto = build_automation(svc)
    return svc


async def connect(env, fake, want=("mail.read", "calendar.read", "tasks")):
    code, state = fake.authorize(env.google.auth.begin(list(want)))
    await env.google.auth.complete(code, state)


def google_client(env):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_google_api(env.google, env.audit))
    return TestClient(app)


def automation_client(env):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_automation_api(env.auto))
    return TestClient(app)


def set_local(todo, tid, **cols):
    """Test-only direct write: bump a to-do's columns (title/due/updated_at/...) without going through the public
    API, to construct deterministic last-write-wins scenarios (Todo itself has no general "edit" method yet)."""
    sets = ", ".join(f"{k}=?" for k in cols)
    with todo.st.conn:
        todo.st.conn.execute(f"update todo set {sets} where id=?", (*cols.values(), tid))


# ------------------------------------------------------------------ TasksProvider CRUD
async def test_not_connected_raises_auth_required(env):
    with pytest.raises(AuthRequired):
        await env.google.tasks.list_remote()
    with pytest.raises(AuthRequired):
        await env.google.tasks.create_remote("x")


async def test_crud_against_fake_google(env, fake):
    await connect(env, fake)
    t = env.google.tasks
    created = await t.create_remote("Buy milk", due="2026-10-01T00:00:00.000Z")
    assert created["title"] == "Buy milk" and created["done"] is False and created["id"] in fake.tasks
    items = await t.list_remote()
    assert len(items) == 1 and items[0]["id"] == created["id"]
    updated = await t.update_remote(created["id"], title="Buy oat milk", done=True)
    assert updated["title"] == "Buy oat milk" and updated["done"] is True
    await t.delete_remote(created["id"])
    assert created["id"] not in fake.tasks
    assert await t.list_remote() == []


# ------------------------------------------------------------------ sync: creation
async def test_new_local_item_creates_remote_task_and_links(env, fake):
    await connect(env, fake)
    todo = env.auto.todo
    todo.add("Buy milk")
    summary = await sync_todo_google(todo, env.google.tasks, env.audit)
    assert summary == {"created_local": 0, "created_remote": 1, "updated_local": 0, "updated_remote": 0, "conflicts": 0}
    row = todo.list()[0]
    assert row["google_task_id"] and row["google_task_id"] in fake.tasks
    assert fake.tasks[row["google_task_id"]]["title"] == "Buy milk"


async def test_new_remote_task_creates_local_row(env, fake):
    await connect(env, fake)
    fake.add_task(title="Remote thing", due="")
    summary = await sync_todo_google(env.auto.todo, env.google.tasks, env.audit)
    assert summary == {"created_local": 1, "created_remote": 0, "updated_local": 0, "updated_remote": 0, "conflicts": 0}
    row = env.auto.todo.list()[0]
    assert row["title"] == "Remote thing" and row["google_task_id"] in fake.tasks


async def test_a_second_pass_with_nothing_changed_is_a_no_op(env, fake):
    await connect(env, fake)
    todo = env.auto.todo
    todo.add("Stable item")
    await sync_todo_google(todo, env.google.tasks, env.audit)
    summary = await sync_todo_google(todo, env.google.tasks, env.audit)
    assert summary == {"created_local": 0, "created_remote": 0, "updated_local": 0, "updated_remote": 0, "conflicts": 0}


# ------------------------------------------------------------------ sync: last-write-wins conflicts
async def test_local_newer_overwrites_remote_and_audits_both_versions(env, fake):
    await connect(env, fake)
    todo = env.auto.todo
    row = todo.add("Old title")
    await sync_todo_google(todo, env.google.tasks, env.audit)          # first pass: creates + links
    gid = todo.list()[0]["google_task_id"]
    fake.tasks[gid]["updated"] = "2020-01-01T00:00:00Z"                # remote: old
    set_local(todo, row["id"], title="New title", updated_at="2030-01-01T00:00:00+00:00")   # local: new

    before = len(env.audit.query(action="todo.google_sync.conflict"))
    summary = await sync_todo_google(todo, env.google.tasks, env.audit)
    assert summary["updated_remote"] == 1 and summary["conflicts"] == 1 and summary["updated_local"] == 0
    assert fake.tasks[gid]["title"] == "New title"                     # local won: pushed to remote

    recs = env.audit.query(action="todo.google_sync.conflict")
    assert len(recs) == before + 1
    meta = recs[0]["meta"]
    assert meta["winner"] == "local"
    assert meta["local_title"] == "New title" and meta["remote_title"] == "Old title"   # BOTH versions kept, not just the winner


async def test_remote_newer_overwrites_local_and_audits_both_versions(env, fake):
    await connect(env, fake)
    todo = env.auto.todo
    row = todo.add("Old title")
    await sync_todo_google(todo, env.google.tasks, env.audit)
    gid = todo.list()[0]["google_task_id"]
    fake.tasks[gid]["title"] = "Server edit"
    fake.tasks[gid]["updated"] = "2030-01-01T00:00:00Z"                # remote: new
    set_local(todo, row["id"], updated_at="2020-01-01T00:00:00+00:00")  # local: old, unchanged content

    before = len(env.audit.query(action="todo.google_sync.conflict"))
    summary = await sync_todo_google(todo, env.google.tasks, env.audit)
    assert summary["updated_local"] == 1 and summary["conflicts"] == 1 and summary["updated_remote"] == 0
    assert todo.list()[0]["title"] == "Server edit"                    # remote won: applied locally

    recs = env.audit.query(action="todo.google_sync.conflict")
    assert len(recs) == before + 1
    meta = recs[0]["meta"]
    assert meta["winner"] == "remote"
    assert meta["remote_title"] == "Server edit" and meta["local_title"] == "Old title"  # BOTH versions kept


# ------------------------------------------------------------------ settings + manual trigger endpoints
def test_sync_enabled_setting_round_trips_through_its_endpoint(env):
    c = google_client(env)
    assert c.get("/api/google/tasks/status").json() == {"connected": False, "sync_enabled": False}
    r = c.put("/api/google/tasks/sync-enabled", json={"enabled": True}).json()
    assert r["sync_enabled"] is True
    assert c.get("/api/google/tasks/status").json()["sync_enabled"] is True
    r2 = c.put("/api/google/tasks/sync-enabled", json={"enabled": False}).json()
    assert r2["sync_enabled"] is False


async def test_tasks_status_reflects_the_connected_scope(env, fake):
    c = google_client(env)
    assert c.get("/api/google/tasks/status").json()["connected"] is False
    await connect(env, fake)
    assert c.get("/api/google/tasks/status").json()["connected"] is True


async def test_manual_sync_endpoint_invokes_the_sync_function(env, fake):
    await connect(env, fake)
    env.auto.todo.add("Manual sync me")
    c = automation_client(env)
    r = c.post("/api/todo/google-sync")
    assert r.status_code == 200
    assert r.json()["created_remote"] == 1
    assert len(fake.tasks) == 1


def test_manual_sync_without_the_scope_is_auth_required(env):
    c = automation_client(env)
    r = c.post("/api/todo/google-sync")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "AUTH_REQUIRED"
