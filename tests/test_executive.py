"""PD-40 / DB-X1: executive.rank - one ordered list over goals, tasks, ideas, mail follow-ups and watches."""
import datetime

from kai.executive import Executive, Item, rank, score
from kai.goal_tracker import GoalTracker
from kai.store import Store

NOW = datetime.datetime(2026, 10, 7, 9, 0, tzinfo=datetime.UTC)


def iso(**kw):
    return (NOW - datetime.timedelta(**kw)).isoformat()


ITEMS = [
    Item("goal", "1", "Ship the Q4 report", importance=0.9, progress=0.4, stalled_days=9),
    Item("task", "2", "Pay electricity bill", due=(NOW + datetime.timedelta(hours=20)).isoformat(), importance=0.7, effort=0.5),
    Item("idea", "3", "Try a new note app", importance=0.3, effort=3),
    Item("mail", "4", "Reply to landlord", importance=0.8, age_days=2, effort=0.5),
    Item("watch", "5", "Flight price dropped", importance=0.5, age_days=0.1, effort=0.2),
    Item("task", "6", "Overdue tax filing", due=(NOW - datetime.timedelta(days=1)).isoformat(), importance=0.8, effort=2),
]


def test_deterministic_order_on_fixed_fixture():
    a = [i.ref for i in rank(ITEMS, NOW)]
    assert a == [i.ref for i in rank(list(reversed(ITEMS)), NOW)]
    # quick, due-today wins first; overdue-but-big (6) next; the stalled goal (1) beats only the idle idea (3)
    assert a == ["2", "5", "6", "4", "1", "3"]


def test_every_item_has_a_reason_and_score():
    for r in rank(ITEMS, NOW):
        assert r.score > 0 and len(r.reason) > 15
    reasons = {r.ref: r.reason for r in rank(ITEMS, NOW)}
    assert "overdue" in reasons["6"] and "due in" in reasons["2"] and "no progress" in reasons["1"]


def test_effort_lowers_score_and_urgency_raises_it():
    base = Item("task", "a", "x", importance=0.7, effort=1)
    assert score(Item("task", "a", "x", importance=0.7, effort=4), NOW)[0] < score(base, NOW)[0]
    soon = Item("task", "a", "x", importance=0.7, effort=1, due=(NOW + datetime.timedelta(hours=5)).isoformat())
    assert score(soon, NOW)[0] > score(base, NOW)[0]


def test_limit_and_kind_filter():
    assert len(rank(ITEMS, NOW, limit=3)) == 3
    assert {r.kind for r in rank(ITEMS, NOW, kinds={"task"})} == {"task"}


def test_collectors_read_stores(tmp_path):
    st = Store(tmp_path / "d.db")
    gt = GoalTracker(st)
    gid = gt.create_goal("Learn Spanish")
    st.create_task("web", "me", "write the invoice")
    with st.conn:
        st.conn.execute("update goal set updated_at=? where id=?", (iso(days=10), gid))
    ex = Executive(st, clock=lambda: NOW)
    got = {(i.kind, i.title) for i in ex.collect()}
    assert ("goal", "Learn Spanish") in got and any(k == "task" and "invoice" in t for k, t in got)
    top = ex.rank()
    assert top and all(r.reason for r in top)
    done = st.create_task("web", "me", "already done")
    with st.conn:
        st.conn.execute("update task set status='Done' where id=?", (done,))
    assert not any("already done" in i.title for i in ex.collect())


def test_todo_due_dates_feed_urgency(tmp_path):
    from kai.automation.todo import Todo
    st = Store(tmp_path / "d.db")
    Todo(st).add("File GST", due=(NOW + datetime.timedelta(hours=10)).isoformat())
    top = Executive(st, clock=lambda: NOW).rank()
    assert top[0].ref.startswith("todo:") and "due in" in top[0].reason
