import itertools

import pytest

from kai.states import IllegalTransition, Status, can_transition
from kai.store import BudgetExceeded, Store

LEGAL = {
    ("Queued", "Planning"), ("Planning", "Running"), ("Running", "Review"), ("Review", "Running"),
    ("Review", "AwaitingApproval"), ("Running", "AwaitingApproval"), ("AwaitingApproval", "Running"), ("Review", "Done"),
    ("Running", "Failed"), ("Planning", "Failed"), ("Review", "Failed"), ("AwaitingApproval", "Failed"),
}


def test_transition_matrix():
    for a, b in itertools.product(Status, Status):
        assert can_transition(a, b) == ((a.value, b.value) in LEGAL), (a, b)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


def test_create_and_get(st):
    tid = st.create_task("telegram", "u1", "hello")
    t = st.get_task(tid)
    assert t["status"] == "Queued" and t["channel"] == "telegram" and t["message"] == "hello"


def test_transition_persisted_and_illegal(st):
    tid = st.create_task("cli", "me", "x")
    st.transition(tid, "Planning")
    assert st.get_task(tid)["status"] == "Planning"
    with pytest.raises(IllegalTransition):
        st.transition(tid, "Done")
    assert st.get_task(tid)["status"] == "Planning"


def test_done_sets_done_at(st):
    tid = st.create_task("cli", "me", "x")
    for s in ("Planning", "Running", "Review", "Done"):
        st.transition(tid, s)
    assert st.get_task(tid)["done_at"]


def test_trace_ordered(st):
    tid = st.create_task("cli", "me", "x")
    st.add_trace(tid, "manager", thought="t1")
    st.add_trace(tid, "manager", action="a", observation="o")
    tr = st.get_trace(tid)
    assert [r["seq"] for r in tr] == [1, 2] and tr[1]["action"] == "a"


def test_checkpoint_resume_survives_reopen(tmp_path):
    p = tmp_path / "k.db"
    s1 = Store(p)
    tid = s1.create_task("cli", "me", "x")
    s1.transition(tid, "Planning")
    s1.set_plan(tid, ["a", "b", "c"])
    s1.transition(tid, "Running")
    s1.checkpoint(tid, 0, "out-a")
    s1.checkpoint(tid, 1, "out-b")
    del s1  # simulate crash
    r = Store(p).resume_point(tid)
    assert r["next_step"] == 2 and r["plan"] == ["a", "b", "c"] and r["outputs"] == ["out-a", "out-b"]


def test_checkpoint_idempotent(st):
    tid = st.create_task("cli", "me", "x")
    st.checkpoint(tid, 0, "first")
    st.checkpoint(tid, 0, "second")
    assert st.resume_point(tid)["outputs"] == ["first"]


def test_incomplete_tasks_listed_for_restart(st):
    a = st.create_task("cli", "me", "a")
    b = st.create_task("cli", "me", "b")
    for s in ("Planning", "Running"):
        st.transition(a, s)
    for s in ("Planning", "Failed"):
        st.transition(b, s)
    assert st.incomplete_tasks() == [a]


def test_budget(st):
    tid = st.create_task("cli", "me", "x")
    st.add_tokens(tid, 100)
    assert st.get_task(tid)["cloud_tokens"] == 100
    st.check_budget(tid, per_task=200)
    st.add_tokens(tid, 150)
    with pytest.raises(BudgetExceeded):
        st.check_budget(tid, per_task=200)


def test_wal_enabled(st):
    assert st.conn.execute("pragma journal_mode").fetchone()[0] == "wal"


async def test_async_view_and_atx_run_off_loop(tmp_path):
    import threading
    s = Store(tmp_path / "k.db")
    tid = await s.a.create_task("web", "u", "hi")
    assert (await s.a.get_task(tid))["message"] == "hi"
    seen = []
    await s.atx(lambda c: seen.append(threading.current_thread() is threading.main_thread()))
    assert seen == [False]
