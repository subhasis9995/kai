"""PTM-22: durable team runs and their work-board rows."""
import pytest

from kai.store import Store
from kai.teams.spec import RoleSpec, TeamSpec
from kai.teams.store import TeamStore
from kai.work import team_rows

pytestmark = pytest.mark.fast


def team():
    return TeamSpec("t", "T", "fanout_join", [RoleSpec.from_dict({"role_id": "a"}), RoleSpec.from_dict({"role_id": "b", "origin": "drafted"})], {"join": "b"})


@pytest.fixture
def ts(tmp_path):
    return TeamStore(Store(tmp_path / "s.db"))


def test_create_and_read_back_a_run_with_its_members(ts):
    rid = ts.create_run("chat1", "compare options", team())
    r = ts.get_run(rid)
    assert r["status"] == "planning" and r["task_text"] == "compare options" and r["team"].role("b").origin == "drafted"
    assert [(m["role_id"], m["status"]) for m in ts.members(rid)] == [("a", "queued"), ("b", "queued")]
    assert ts.list_runs("chat1")[0]["run_id"] == rid and ts.list_runs("other") == []


def test_status_member_updates_cost_and_result(ts):
    rid = ts.create_run("c", "t", team())
    ts.update_member(rid, "a", status="running", step="searching")
    ts.update_member(rid, "a", status="done", cost=0.1, result={"text": "found"})
    ts.update_member(rid, "a", cost=0.05)
    m = {x["role_id"]: x for x in ts.members(rid)}["a"]
    assert m["status"] == "done" and abs(m["cost_usd"] - 0.15) < 1e-9 and m["result"] == {"text": "found"} and m["started_at"] and m["ended_at"]
    assert ts.add_cost(rid, 0.2) == pytest.approx(0.2)
    ts.set_status(rid, "partial", step="b failed")
    r = ts.get_run(rid)
    assert r["status"] == "partial" and r["ended_at"] and r["step"] == "b failed"
    with pytest.raises(ValueError):
        ts.set_status(rid, "bogus")
    with pytest.raises(ValueError):
        ts.update_member(rid, "a", status="bogus")


def test_work_board_rows_show_run_and_members_and_tag_drafted(ts):
    rid = ts.create_run("c1", "compare options", team())
    ts.set_status(rid, "running")
    ts.update_member(rid, "a", status="done")
    rows = {r["id"]: r for r in team_rows(ts)}
    run = rows[rid]
    assert run["status"] == "running" and run["cancel"] is True and run["session"] == "c1" and run["step"] == "1 of 2 agents done"
    assert run["title"].startswith("Team: compare")
    assert rows[f"{rid}:b"]["title"] == "b (drafted)" and rows[f"{rid}:a"]["status"] == "done"
    ts.set_status(rid, "partial")
    assert {r["id"]: r for r in team_rows(ts)}[rid]["status"] == "done"
