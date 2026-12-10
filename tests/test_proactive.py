"""PD-42 / DB-X4: proactive triggers - one inbox item each, deduped, quiet hours respected."""
import datetime

import pytest

from kai.automation.inbox import Inbox
from kai.automation.todo import Todo
from kai.goal_tracker import GoalTracker
from kai.proactive import Proactive
from kai.store import Store

NOW = datetime.datetime(2026, 10, 7, 10, 0, tzinfo=datetime.UTC)


def ago(**kw):
    return (NOW - datetime.timedelta(**kw)).isoformat()


@pytest.fixture
def env(tmp_path):
    st = Store(tmp_path / "d.db")
    inbox = Inbox(st, None, lambda: "UTC", None, clock=lambda: NOW)
    todo, gt = Todo(st), GoalTracker(st)
    return st, inbox, todo, gt, Proactive(st, inbox, clock=lambda: NOW)


def seed(st, inbox, todo, gt):
    todo.add("Pay rent", due=(NOW + datetime.timedelta(hours=30)).isoformat())
    todo.add("Far away task", due=(NOW + datetime.timedelta(days=9)).isoformat())
    gid = gt.create_goal("Learn Spanish")
    with st.conn:
        st.conn.execute("update goal set updated_at=? where id=?", (ago(days=10), gid))
        st.conn.execute("insert into inbox(ts,category,title,body,link,read,dismissed,urgent) values(?,?,?,?,?,0,0,0)",
                        (ago(hours=30), "mail", "Landlord: lease renewal", "", "", ))


def test_one_item_per_trigger_and_none_duplicated_on_rerun(env):
    st, inbox, todo, gt, pro = env
    seed(st, inbox, todo, gt)
    made = pro.run()
    kinds = sorted(m["kind"] for m in made)
    assert kinds == ["deadline", "mail", "stalled"]
    assert pro.run() == []                       # same triggers, same uids: nothing new
    titles = [i["title"] for i in inbox.list()]
    assert any("Pay rent" in t for t in titles) and not any("Far away" in t for t in titles)


def test_nothing_during_quiet_hours(env):
    st, inbox, todo, gt, pro = env
    seed(st, inbox, todo, gt)
    inbox.set_prefs(quiet_enabled=True, quiet_start="09:00", quiet_end="11:00")
    assert inbox.in_quiet_hours(NOW) and pro.run() == []
    inbox.set_prefs(quiet_enabled=False)
    assert len(pro.run()) == 3                   # deferred, not lost


def test_done_todo_and_fresh_goal_do_not_trigger(env):
    st, inbox, todo, gt, pro = env
    t = todo.add("Soon", due=(NOW + datetime.timedelta(hours=5)).isoformat())
    todo.done(t["id"])
    gt.create_goal("Fresh goal")
    assert pro.run() == []


def test_own_items_are_never_retriggered(env):
    st, inbox, todo, gt, pro = env
    seed(st, inbox, todo, gt)
    pro.run()
    with st.conn:
        st.conn.execute("update inbox set ts=?", (ago(days=3),))
    later = Proactive(st, inbox, clock=lambda: NOW + datetime.timedelta(days=3))
    assert not [m for m in later.run() if m["title"].startswith("Still unanswered: Still")]
