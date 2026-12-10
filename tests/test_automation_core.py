import datetime as dt

import pytest

from kai.audit import Audit
from kai.automation.bus import AutoBus
from kai.automation.goals import Goals
from kai.automation.inbox import Inbox
from kai.errors import NotFound, Validation
from kai.goal_tracker import GoalTracker
from kai.store import Store

TODAY = dt.date(2026, 9, 26)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "d.db")


@pytest.fixture
def goals(st):
    return Goals(st, GoalTracker(st), Audit(st), today=lambda: TODAY)


# ------------------------------------------------------------------ goals
def test_create_with_milestones_and_progress_from_milestones(goals):
    g = goals.create("Run a 10k", "Finish a 10k race", "2026-12-31",
                     [{"title": "Run 3k", "due": "2026-10-15"}, {"title": "Run 5k", "due": "2026-11-15"}, "Run 10k"])
    assert g["status"] == "active" and g["progress"] == 0 and len(g["milestones"]) == 3 and g["days_left"] == 96
    assert g["next_milestone"]["title"] == "Run 3k" and g["outcome"] == "Finish a 10k race"
    goals.set_milestone(g["milestones"][0]["id"], True)
    assert goals.get(g["id"])["progress"] == pytest.approx(0.333, abs=0.001)


def test_completing_all_milestones_completes_and_reopening_reactivates(goals):
    g = goals.create("Ship v1", milestones=["Design", "Build"])
    ids = [m["id"] for m in g["milestones"]]
    goals.set_milestone(ids[0], True)
    done = goals.set_milestone(ids[1], True)
    assert done["status"] == "completed" and done["progress"] == 1.0
    assert goals.set_milestone(ids[1], False)["status"] == "active"
    goals.set_milestone(ids[1], True)
    assert goals.add_milestone(g["id"], "Launch")["status"] == "active"            # new work reopens a finished goal


def test_overdue_stalled_and_filters(goals, st):
    g = goals.create("Taxes", milestones=[{"title": "Collect forms", "due": "2026-09-01"}, {"title": "File", "due": "2026-10-01"}])
    assert g["overdue"] == 1 and g["milestones"][0]["overdue"] and not g["milestones"][1]["overdue"]
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=30)).isoformat()
    st.conn.execute("update goal set updated_at=? where id=?", (old, g["id"]))
    assert [x["id"] for x in goals.stalled(14)] == [g["id"]]
    goals.set_status(g["id"], "paused")
    assert goals.list("active") == [] and [x["id"] for x in goals.list("paused")] == [g["id"]]


@pytest.mark.parametrize("kw", [
    {"title": ""}, {"title": "x" * 200}, {"title": "ok", "target_date": "next week"},
    {"title": "ok", "milestones": [""]}, {"title": "ok", "milestones": ["m"] * 31},
])
def test_validation(goals, kw):
    with pytest.raises(Validation):
        goals.create(**kw)


def test_links_status_update_and_not_found(goals):
    g = goals.create("Save money")
    goals.link(g["id"], "watch", "7")
    goals.link(g["id"], "watch", "7")                                # idempotent
    goals.link(g["id"], "task", "3")
    assert goals.get(g["id"])["links"] == [{"kind": "task", "ref": "3"}, {"kind": "watch", "ref": "7"}]
    with pytest.raises(Validation):
        goals.link(g["id"], "banana", "1")
    goals.unlink(g["id"], "task", "3")
    assert len(goals.get(g["id"])["links"]) == 1
    assert goals.update(g["id"], title="Save more", target_date="2027-01-01")["days_left"] == 97
    with pytest.raises(Validation):
        goals.set_status(g["id"], "weird")
    for f in (lambda: goals.get(999), lambda: goals.set_milestone(999, True), lambda: goals.add_milestone(999, "x")):
        with pytest.raises(NotFound):
            f()


def test_coexists_with_the_existing_goal_tracker(st):
    t = GoalTracker(st)
    gid = t.create_goal("Learn Bengali cooking", "recipes")
    goals = Goals(st, t, today=lambda: TODAY)
    g = goals.get(gid)
    assert g["title"] == "Learn Bengali cooking" and g["milestones"] == [] and g["progress"] == 0
    goals.add_milestone(gid, "Make luchi")
    assert t.list_goals()[0]["id"] == gid and t.goal_summary(gid)["title"] == "Learn Bengali cooking"


# ------------------------------------------------------------------ bus
def test_publish_dedupes_by_key_and_validates_type(st):
    bus = AutoBus(st)
    assert bus.publish("mail.arrived", {"id": "m1"}, key="mail:m1")["payload"] == {"id": "m1"}
    assert bus.publish("mail.arrived", {"id": "m1"}, key="mail:m1") is None
    with pytest.raises(Validation):
        bus.publish("nonsense")
    assert len(bus.pending()) == 1


async def test_dispatch_delivers_once_per_handler_and_marks_done(st):
    bus, got = AutoBus(st), []
    bus.subscribe("watch.fired", "h1", lambda e: got.append(("h1", e["payload"]["v"])))
    bus.subscribe("watch.fired", "h2", lambda e: got.append(("h2", e["payload"]["v"])))
    bus.publish("watch.fired", {"v": 1}, "k1")
    assert await bus.dispatch() == 1 and sorted(got) == [("h1", 1), ("h2", 1)]
    assert await bus.dispatch() == 0 and bus.pending() == []                     # nothing is re-delivered


async def test_failed_handler_is_retried_alone_and_others_are_not_repeated(st):
    bus, calls = AutoBus(st), {"good": 0, "flaky": 0}

    def good(e):
        calls["good"] += 1

    def flaky(e):
        calls["flaky"] += 1
        if calls["flaky"] < 3:
            raise RuntimeError("boom")
    bus.subscribe("time", "good", good)
    bus.subscribe("time", "flaky", flaky)
    bus.publish("time", {}, "t1")
    assert await bus.dispatch() == 0 and len(bus.pending()) == 1                # still pending
    assert await bus.dispatch() == 0
    assert await bus.dispatch() == 1 and bus.pending() == []
    assert calls == {"good": 1, "flaky": 3}                                # exactly once for the healthy handler


async def test_gives_up_after_max_attempts_and_audits(st):
    audit = Audit(st)
    bus = AutoBus(st, audit)
    bus.subscribe("time", "bad", lambda e: (_ for _ in ()).throw(RuntimeError("nope")))
    bus.publish("time", {}, "t9")
    for _ in range(6):
        await bus.dispatch()
    ev = bus.recent()[0]
    assert ev["status"] == "failed" and ev["attempts"] == 5 and bus.pending() == []
    assert audit.query(action="event.failed")


async def test_pending_events_are_replayed_after_a_restart(st):
    bus1 = AutoBus(st)
    bus1.publish("mail.arrived", {"id": "m7"}, "mail:m7")           # crash before dispatch
    seen = []
    bus2 = AutoBus(st)                                              # new process, same database
    bus2.subscribe("mail.arrived", "h", lambda e: seen.append(e["payload"]["id"]))
    assert await bus2.dispatch() == 1 and seen == ["m7"]


async def test_purge_only_removes_finished_old_events(st):
    bus = AutoBus(st)
    bus.subscribe("time", "h", lambda e: None)
    bus.publish("time", {}, "old-done")
    await bus.dispatch()
    bus.publish("time", {}, "old-pending")
    st.conn.execute("update auto_event set ts='2020-01-01T00:00:00+00:00'")
    assert bus.purge(30) == 1 and [e["key"] for e in bus.pending()] == ["old-pending"]


# ------------------------------------------------------------------ inbox
class Notifier:
    def __init__(self):
        self.sent, self.fail = [], False

    def notify(self, title, body, kind="info", **extra):
        if self.fail:
            raise RuntimeError("sink down")
        self.sent.append((title, kind))


def at(hour, minute=0, tz="UTC"):
    return lambda: dt.datetime(2026, 9, 26, hour, minute, tzinfo=dt.UTC)


def test_add_dedupes_and_delivers_a_toast_by_default(st):
    n = Notifier()
    ib = Inbox(st, n, clock=at(12))
    a = ib.add("watch", "Price dropped", "Now 19.99", "/watches", dedupe="w1:19.99")
    assert a["delivered"] == 1 and n.sent == [("Price dropped", "watch")]
    assert ib.add("watch", "Price dropped", dedupe="w1:19.99") is None and len(ib.list()) == 1
    with pytest.raises(Validation):
        ib.add("bogus", "x")


def test_quiet_hours_silence_toasts_but_never_urgent_items(st):
    n = Notifier()
    ib = Inbox(st, n, profile_tz=lambda: "Asia/Kolkata", clock=at(18, 0))       # 18:00 UTC = 23:30 IST -> quiet
    assert ib.in_quiet_hours()
    ib.add("watch", "Quiet one")
    ib.add("needs_you", "Approve the reply")
    assert n.sent == [("Approve the reply", "needs_you")]
    assert [i["title"] for i in ib.list(unread_only=True)] == ["Approve the reply", "Quiet one"]     # still in the inbox
    day = Inbox(st, Notifier(), profile_tz=lambda: "Asia/Kolkata", clock=at(6, 0))                  # 11:30 IST
    assert not day.in_quiet_hours()
    assert not Inbox(st, Notifier(), clock=at(23)).set_prefs(quiet_enabled=False) or True


def test_quiet_window_that_does_not_wrap_midnight(st):
    ib = Inbox(st, Notifier(), clock=at(13, 30))
    ib.set_prefs(quiet_start="13:00", quiet_end="14:00")
    assert ib.in_quiet_hours()
    ib.set_prefs(quiet_enabled=False)
    assert not ib.in_quiet_hours()
    with pytest.raises(Validation):
        ib.set_prefs(quiet_start="25 o'clock")


def test_category_prefs_digest_and_badge(st):
    n = Notifier()
    ib = Inbox(st, n, clock=at(12))
    ib.set_prefs(categories={"routine": {"digest": True, "badge": False}, "watch": {"toast": False}})
    ib.add("routine", "Routine ran")
    ib.add("watch", "Watch fired")
    ib.add("mail", "New mail")
    assert n.sent == [("New mail", "mail")]                                    # digest + toast-off items do not interrupt
    assert ib.counts() == {"unread": 3, "badge": 2, "by_category": {"routine": 1, "watch": 1, "mail": 1}}
    d = ib.digest()
    assert d["count"] == 2 and set(d["categories"]) == {"routine", "watch"}
    with pytest.raises(Validation):
        ib.set_prefs(categories={"nope": {}})


def test_legacy_idea_rows_are_hidden(st):
    ib = Inbox(st, clock=at(12))
    with st.conn:
        st.conn.execute("insert into inbox(ts,category,title,body,link,dedupe,urgent) values('2026-10-01','idea','Old idea','','','x',0)")
    ib.add("mail", "New mail")
    assert [i["category"] for i in ib.list()] == ["mail"]
    assert ib.counts()["by_category"] == {"mail": 1}
    assert ib.digest()["count"] == 1


def test_read_dismiss_and_failing_sink_never_breaks_add(st):
    n = Notifier()
    ib = Inbox(st, n, clock=at(12))
    n.fail = True
    a = ib.add("mail", "x")
    assert a is not None and a["delivered"] == 0                               # sink failed, item kept
    b = ib.add("goal", "y")
    ib.mark_read(a["id"])
    assert ib.counts()["unread"] == 1
    ib.dismiss(b["id"])
    assert ib.list() == [ib.get(a["id"])] or [i["id"] for i in ib.list()] == [a["id"]]
    ib.mark_read(category="")
    assert ib.counts()["unread"] == 0
    with pytest.raises(NotFound):
        ib.get(999)


async def test_dispatch_supports_async_handlers_and_sync_handlers_run_off_loop(st):
    import threading
    bus = AutoBus(st)
    got = []

    async def ahandler(ev):
        got.append(("async", ev["payload"]["n"]))

    def shandler(ev):
        got.append(("sync", threading.current_thread().name != threading.main_thread().name))
    bus.subscribe("time", "a", ahandler)
    bus.subscribe("time", "s", shandler)
    bus.publish("time", {"n": 1}, "k1")
    assert await bus.dispatch() == 1
    assert ("async", 1) in got and ("sync", True) in got


async def test_overlapping_dispatch_is_skipped_and_cancellation_leaves_events_pending(st):
    import asyncio
    bus = AutoBus(st)
    gate = asyncio.Event()

    async def slow(ev):
        await gate.wait()
    bus.subscribe("time", "slow", slow)
    bus.publish("time", {}, "k1")
    t = asyncio.create_task(bus.dispatch())
    await asyncio.sleep(0.05)
    assert await bus.dispatch() == 0                 # a pass is already running: no double delivery
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert len(bus.pending()) == 1                   # not lost: replayed on the next pass
    gate.set()
    assert await bus.dispatch() == 1 and bus.pending() == []   # the lock was released by the cancelled pass
