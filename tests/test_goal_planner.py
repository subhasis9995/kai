"""PD-43 / DB-X2: H1 goal decomposition is a proposal; nothing starts before approval. Velocity + stall flag."""
import datetime
import json

import pytest

from kai.automation.goals import Goals
from kai.automation.todo import Todo
from kai.errors import NotFound, Validation
from kai.goal_planner import GoalPlanner
from kai.store import Store

PLAN = json.dumps({"milestones": [{"title": "Learn the alphabet and basics", "due_days": 14},
                                  {"title": "Hold a 5 minute conversation", "due_days": 60}],
                   "tasks": [{"title": "Install a language app", "milestone": 1}, {"title": "Book a weekly tutor"}]})


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    goals, todo = Goals(st), Todo(st)
    calls = []

    async def ask(kind, prompt):
        calls.append((kind, prompt))
        return PLAN
    return st, goals, todo, GoalPlanner(st, goals, todo, ask), calls


async def test_proposal_created_nothing_started(env):
    st, goals, todo, gp, calls = env
    g = goals.create("Learn Spanish", outcome="Chat with my in-laws")
    p = await gp.propose(g["id"])
    assert p["status"] == "proposed" and len(p["milestones"]) == 2 and len(p["tasks"]) == 2
    assert calls[0][0] == "goal_plan" and "Learn Spanish" in calls[0][1]
    assert goals.get(g["id"])["milestones"] == [] and todo.list() == []     # nothing started


async def test_approve_creates_milestones_and_linked_todos(env):
    st, goals, todo, gp, _ = env
    g = goals.create("Learn Spanish")
    p = await gp.propose(g["id"])
    out = gp.approve(p["id"])
    assert out["status"] == "approved"
    got = goals.get(g["id"])
    assert [m["title"] for m in got["milestones"]][0].startswith("Learn the alphabet")
    assert got["milestones"][0]["due"] != ""
    assert {t["title"] for t in todo.list()} == {"Install a language app", "Book a weekly tutor"}
    assert all(t["goal_id"] == g["id"] for t in todo.list())
    with pytest.raises(Validation):
        gp.approve(p["id"])   # only once


async def test_reject_and_partial_approval(env):
    st, goals, todo, gp, _ = env
    g = goals.create("Learn Spanish")
    p = await gp.propose(g["id"])
    gp.approve(p["id"], milestones=[1], tasks=[])
    assert len(goals.get(g["id"])["milestones"]) == 1 and todo.list() == []
    p2 = await gp.propose(g["id"])
    gp.reject(p2["id"])
    assert gp.get(p2["id"])["status"] == "rejected" and len(goals.get(g["id"])["milestones"]) == 1
    with pytest.raises(NotFound):
        gp.get(9999)


async def test_bad_model_output_is_a_clean_error(env):
    st, goals, todo, gp, _ = env
    gp.ask = lambda kind, prompt: "no json here"
    g = goals.create("X goal")
    with pytest.raises(Validation):
        await gp.propose(g["id"])


def test_velocity_and_stall_flag(env):
    st, goals, todo, gp, _ = env
    now = datetime.datetime.now(datetime.UTC)
    g = goals.create("Run", milestones=["a", "b", "c", "d"])
    ids = [m["id"] for m in goals.get(g["id"])["milestones"]]
    goals.set_milestone(ids[0], True)
    goals.set_milestone(ids[1], True)
    with st.conn:
        st.conn.execute("update goal_milestone set done_at=? where id=?", ((now - datetime.timedelta(days=5)).isoformat(), ids[0]))
        st.conn.execute("update goal_milestone set done_at=? where id=?", ((now - datetime.timedelta(days=2)).isoformat(), ids[1]))
    v = gp.velocity(g["id"])
    assert v["done"] == 2 and v["remaining"] == 2 and v["per_week"] == 0.5 and v["stalled"] is False and v["eta_days"] == 28
    with st.conn:
        st.conn.execute("update goal_milestone set done_at=? where goal_id=?", ((now - datetime.timedelta(days=40)).isoformat(), g["id"]))
    v2 = gp.velocity(g["id"])
    assert v2["stalled"] is True and v2["per_week"] == 0.0 and v2["eta_days"] is None
