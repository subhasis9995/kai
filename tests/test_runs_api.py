"""Generic durable-runs API (PC-23/C-R5): GET /api/runs (filter by kind/status), GET /api/runs/{id}."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.errors import install_handlers
from kai.runs import RunStore
from kai.runs_api import make_runs_api
from kai.store import Store


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    rs = RunStore(st)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_runs_api(st))
    return TestClient(app), rs


def test_list_runs_across_kinds(env):
    c, rs = env
    b = rs.create("browser", "look something up")
    r = rs.create("routine", "water the plants")
    rows = c.get("/api/runs").json()["runs"]
    assert {x["id"] for x in rows} == {b, r}
    assert "history" not in rows[0] and "trace" not in rows[0]   # list() returns summaries


def test_list_runs_filters_by_kind(env):
    c, rs = env
    b = rs.create("browser", "look something up")
    rs.create("routine", "water the plants")
    rows = c.get("/api/runs", params={"kind": "browser"}).json()["runs"]
    assert [x["id"] for x in rows] == [b]


def test_list_runs_filters_by_status(env):
    c, rs = env
    a = rs.create("chat", "goal a")
    b = rs.create("chat", "goal b")
    rs.update(b, status="done")
    rows = c.get("/api/runs", params={"status": "done"}).json()["runs"]
    assert [x["id"] for x in rows] == [b]
    assert all(x["status"] == "running" for x in c.get("/api/runs", params={"status": "running"}).json()["runs"]
               if x["id"] == a)


def test_list_runs_respects_limit_cap(env):
    c, rs = env
    for i in range(3):
        rs.create("chat", f"goal {i}")
    assert len(c.get("/api/runs", params={"limit": 2}).json()["runs"]) == 2


def test_get_run_returns_full_detail_including_history_and_trace(env):
    c, rs = env
    rid = rs.create("routine", "water the plants")
    rs.update(rid, history=["a"], trace=[{"step": 1}], final="done watering")
    row = c.get(f"/api/runs/{rid}").json()
    assert row["history"] == ["a"]
    assert row["trace"] == [{"step": 1}]
    assert row["final"] == "done watering"
    assert row["kind"] == "routine"


def test_get_unknown_run_is_404(env):
    c, _rs = env
    resp = c.get("/api/runs/does-not-exist")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
