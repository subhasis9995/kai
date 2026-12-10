"""One progress rule for the `goal` table (shared by GoalTracker and automation Goals): milestones first, else linked tasks;
a goal with open milestones is never completed because its tasks are done. Also the goals brief used as chat context."""
import datetime as dt

import pytest

from kai.audit import Audit
from kai.automation.goals import Goals, goal_progress
from kai.goal_tracker import GoalTracker
from kai.store import Store

TODAY = dt.date(2026, 9, 26)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "d.db")


@pytest.fixture
def both(st):
    gt = GoalTracker(st)
    return gt, Goals(st, gt, Audit(st), today=lambda: TODAY)


def _task(st, status):
    with st.conn:
        return st.conn.execute("insert into task(channel, sender, message, status, created_at) values('cli','me','t',?,'x')",
                               (status,)).lastrowid


def test_tasks_alone_drive_progress_when_there_are_no_milestones(st, both):
    gt, goals = both
    g = goals.create("Write the book")
    goals.link(g["id"], "task", str(_task(st, "Done")))
    goals.link(g["id"], "task", str(_task(st, "Running")))
    assert goal_progress(st.conn, g["id"])["source"] == "tasks"
    assert goals.get(g["id"])["progress"] == 0.5          # Goals reads the same rule live
    assert gt.update_progress(g["id"]) == 0.5


def test_done_tasks_never_complete_a_goal_with_open_milestones(st, both):
    gt, goals = both
    g = goals.create("Run a 10k", milestones=["Run 3k", "Run 5k"])
    goals.link(g["id"], "task", str(_task(st, "Done")))
    assert gt.update_progress(g["id"]) == 0.0              # milestone share, not the 100% task share
    got = goals.get(g["id"])
    assert got["status"] == "active" and got["progress"] == 0.0
    goals.set_milestone(got["milestones"][0]["id"], True)
    assert gt.update_progress(g["id"]) == 0.5 and goals.get(g["id"])["progress"] == 0.5
    goals.set_milestone(got["milestones"][1]["id"], True)
    assert goals.get(g["id"])["status"] == "completed"
    assert gt.update_progress(g["id"]) == 1.0 and goals.get(g["id"])["status"] == "completed"


def test_tracker_does_not_reactivate_a_paused_goal(st, both):
    gt, goals = both
    g = goals.create("Side project")
    goals.link(g["id"], "task", str(_task(st, "Running")))
    goals.set_status(g["id"], "paused")
    gt.update_progress(g["id"])
    assert goals.get(g["id"])["status"] == "paused"


def test_goal_progress_works_without_milestone_or_task_tables(tmp_path):
    st = Store(tmp_path / "bare.db")
    gt = GoalTracker(st)
    gid = gt.create_goal("Plain")
    assert goal_progress(st.conn, gid, 0.25) == {"progress": 0.25, "source": "none", "complete": False, "open_milestones": 0}
