"""PTR-20 (THR-2, THR-3): the mandate of a pursued thread - settings, done-when criteria, plan steps, asks - and the derived health."""
import datetime as dt

import pytest

from kai.audit import Audit
from kai.automation.goals import goal_progress
from kai.errors import NotFound, Validation
from kai.store import Store
from kai.threads.store import ThreadStore
from kai.usage import Ledger


class Clock:
    def __init__(self):
        self.t = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)

    def __call__(self):
        return self.t.isoformat()

    def advance(self, **kw):
        self.t += dt.timedelta(**kw)


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "m.db")


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def ledger(st):
    return Ledger(st)


@pytest.fixture
def ts(st, clock, ledger):
    return ThreadStore(st, Audit(st), clock, ledger=ledger)


@pytest.fixture
def th(ts):
    t = ts.create("Learn Rust", "async and tokio")
    ts.transition(t["id"], "pursue", outcome="Ship a small async service")
    return t["id"]


def _goal(st, tid):
    return dict(st.conn.execute("select * from goal where thread_id=?", (tid,)).fetchone())


# ---- settings -----------------------------------------------------------------------------------------------------------------

def test_a_new_mandate_has_the_defaults(ts, th):
    m = ts.mandate.get(th)
    assert (m["shape"], m["autonomy"], m["cadence"], m["budget_week"], m["never"], m["prefs"], m["wake_on"]) == ("pursuit", 2, "off", 0.0, [], {}, [])
    assert m["criteria"] == [] and m["steps"] == [] and m["asks"] == [] and m["noop_streak"] == 0 and m["next_wake_at"] == ""


def test_configure_records_each_changed_field_with_its_undo(st, ts, th):
    m = ts.mandate.configure(th, why="to build things", autonomy=3, cadence="weekly", never=["spend money"], wake_on=["signal", "result"],
                             budget_week=2.5, shape="upkeep", prefs={"tone": "short"}, review_on="2027-01-05", parked_until="2026-12-20", due="2027-03-01")
    assert (m["why"], m["autonomy"], m["cadence"], m["never"], m["wake_on"], m["budget_week"], m["shape"]) == (
        "to build things", 3, "weekly", ["spend money"], ["signal", "result"], 2.5, "upkeep")
    assert m["due"] == "2027-03-01" and _goal(st, th)["target_date"] == "2027-03-01"                         # `due` is the goal's target date
    edits = {e["refs"]["field"]: e for e in ts.entries(th, kind="edit") if e["refs"].get("mandate")}
    assert set(edits) == {"why", "autonomy", "cadence", "never", "wake_on", "budget_week", "shape", "prefs", "review_on", "parked_until", "due"}
    assert edits["autonomy"]["refs"]["before"] == 2 and edits["autonomy"]["refs"]["after"] == 3 and edits["autonomy"]["undo"] == {"mandate": {"autonomy": 2}}
    n = len(ts.entries(th, kind="edit"))
    ts.mandate.configure(th, autonomy=3, cadence="weekly")
    assert len(ts.entries(th, kind="edit")) == n and ts.verify(th)["ok"]
    assert ts.get(th)["rev"] == 2                                                                              # pursue only; mandate edits leave rev alone


def test_configure_validates(ts, th):
    for kw in ({"autonomy": 5}, {"autonomy": -1}, {"cadence": "hourly"}, {"shape": "hobby"}, {"never": "x"}, {"never": ["a"] * 21}, {"wake_on": ["boredom"]},
               {"budget_week": -1}, {"due": "soon"}, {"review_on": "later"}, {"parked_until": "x"}, {"prefs": []}, {"why": "w" * 2001}, {"bogus": 1}):
        with pytest.raises(Validation):
            ts.mandate.configure(th, **kw)


def test_a_thread_that_is_not_pursued_has_no_mandate_to_change(ts):
    t = ts.create("Just a note")
    for call in (lambda: ts.mandate.configure(t["id"], autonomy=1), lambda: ts.mandate.add_step(t["id"], "x"),
                 lambda: ts.mandate.add_criterion(t["id"], "x"), lambda: ts.mandate.ask(t["id"], "q?")):
        with pytest.raises(Validation):
            call()
    assert ts.mandate.get(t["id"]) is None


def test_the_mandate_is_kept_when_pursuit_stops_and_resumes(ts, th):
    ts.mandate.configure(th, autonomy=4)
    ts.mandate.add_step(th, "Read the book")
    ts.transition(th, "stop")
    m = ts.mandate.get(th)
    assert m["autonomy"] == 4 and len(m["steps"]) == 1 and m["health"]["health"] is None
    ts.transition(th, "pursue")
    assert ts.mandate.get(th)["autonomy"] == 4


def test_mandate_changes_are_audited_without_content(st, ts, th):
    ts.mandate.configure(th, why="a very private reason")
    rows = [dict(r) for r in st.conn.execute("select * from audit where action='thread.mandate'").fetchall()]
    assert len(rows) == 1 and "private" not in str(rows[0]) and "why" in str(rows[0])


# ---- criteria ----------------------------------------------------------------------------------------------------------------

def test_criteria_count_and_need_evidence(ts, th):
    a = ts.mandate.add_criterion(th, "A service answers requests", kind="evidence")
    b = ts.mandate.add_criterion(th, "I feel comfortable with async", kind="user")
    assert ts.mandate.get(th)["criteria_progress"] == "0/2"
    with pytest.raises(Validation):
        ts.mandate.meet_criterion(th, a["id"])                                       # an evidence criterion needs a reference
    with pytest.raises(Validation):
        ts.mandate.meet_criterion(th, b["id"], by="kai")                             # only the user can say "I feel"
    ts.mandate.meet_criterion(th, a["id"], evidence_ref="run:42")
    ts.mandate.meet_criterion(th, b["id"], by="user")
    m = ts.mandate.get(th)
    assert m["criteria_progress"] == "2/2" and m["criteria"][0]["evidence_ref"] == "run:42" and m["criteria"][0]["met_by"] == "user"
    res = ts.entries(th, kind="result")
    assert len(res) >= 1 and res[0]["refs"]["criterion"] == a["id"]
    ts.mandate.meet_criterion(th, a["id"], met=False)
    assert ts.mandate.get(th)["criteria_progress"] == "1/2"


def test_unknown_criterion_and_step_ids(ts, th):
    with pytest.raises(NotFound):
        ts.mandate.meet_criterion(th, 999, by="user")
    with pytest.raises(NotFound):
        ts.mandate.update_step(th, 999, state="done")


def test_done_is_held_back_by_an_unproven_criterion_unless_overridden(ts, th):
    c = ts.mandate.add_criterion(th, "Ship it", kind="evidence")
    with pytest.raises(Validation, match="Ship it"):
        ts.transition(th, "resolve", resolution="done")
    ts.transition(th, "resolve", resolution="kept")                                   # only "done" needs the proof
    ts.transition(th, "reopen")
    ts.transition(th, "resolve", resolution="done", override=True)
    e = ts.entries(th, kind="state")[-1]
    assert e["refs"]["override"] == [c["id"]] and ts.get(th)["state"] == "resolved"


def test_a_proven_criterion_lets_done_through(ts, th):
    c = ts.mandate.add_criterion(th, "Ship it", kind="evidence")
    ts.mandate.meet_criterion(th, c["id"], evidence_ref="doc:7")
    ts.transition(th, "resolve", resolution="done")
    assert "override" not in ts.entries(th, kind="state")[-1]["refs"]


def test_a_thread_never_pursued_resolves_done_freely(ts):
    t = ts.create("Plain note")
    ts.transition(t["id"], "resolve", resolution="done")
    assert ts.get(t["id"])["resolution"] == "done"


# ---- plan steps --------------------------------------------------------------------------------------------------------------

def test_steps_are_ordered_and_have_a_next_move(ts, th):
    a = ts.mandate.add_step(th, "Read chapter 1", owner="user", by_date="2026-12-10")
    b = ts.mandate.add_step(th, "Write a tiny server", owner="kai", origin="kai")
    assert [s["title"] for s in ts.mandate.get(th)["steps"]] == ["Read chapter 1", "Write a tiny server"] and a["ord"] < b["ord"]
    assert ts.mandate.get(th)["next_move"]["title"] == "Read chapter 1"
    ts.mandate.update_step(th, a["id"], state="done")
    assert ts.mandate.get(th)["next_move"]["title"] == "Write a tiny server"
    ts.mandate.update_step(th, b["id"], state="running", run_id="run_9")
    m = ts.mandate.get(th)
    assert m["steps"][1]["state"] == "running" and m["steps"][1]["run_id"] == "run_9" and m["next_move"]["title"] == "Write a tiny server"
    assert [e["kind"] for e in ts.entries(th) if e["kind"] == "move"] == ["move", "move"]                 # done and running are moves


def test_step_validation(ts, th):
    s = ts.mandate.add_step(th, "x")
    for kw in ({"state": "later"}, {"owner": "robot"}, {"by_date": "soon"}, {"title": " "}):
        with pytest.raises(Validation):
            ts.mandate.update_step(th, s["id"], **kw)
    for call in (lambda: ts.mandate.add_step(th, ""), lambda: ts.mandate.add_step(th, "x", owner="robot"), lambda: ts.mandate.add_step(th, "x", origin="bot")):
        with pytest.raises(Validation):
            call()
    for i in range(49):
        ts.mandate.add_step(th, f"s{i}")
    with pytest.raises(Validation):
        ts.mandate.add_step(th, "one too many")


def test_a_step_may_end_after_the_goal_date(ts, th):
    ts.mandate.configure(th, due="2026-12-31")
    ts.mandate.add_step(th, "Follow-up", by_date="2027-02-01")                           # the milestone-date rule is gone


def test_progress_follows_the_steps_and_ignores_dropped_ones(st, ts, th):
    gid = _goal(st, th)["id"]
    a, b, c = (ts.mandate.add_step(th, n) for n in ("a", "b", "c"))
    assert goal_progress(st.conn, gid)["progress"] == 0 and goal_progress(st.conn, gid)["source"] == "steps"
    ts.mandate.update_step(th, a["id"], state="done")
    ts.mandate.update_step(th, c["id"], state="dropped")
    p = goal_progress(st.conn, gid)
    assert p["progress"] == 0.5 and not p["complete"]
    ts.mandate.update_step(th, b["id"], state="done")
    assert goal_progress(st.conn, gid)["complete"]


# ---- asks --------------------------------------------------------------------------------------------------------------------

def test_an_ask_waits_for_an_answer_and_is_in_the_timeline(ts, th):
    a = ts.mandate.ask(th, "Which book first?", options=["Rust Book", "Rustlings"], default="Rust Book", expires_at="2026-12-05T09:00:00+00:00")
    assert a["state"] == "open" and ts.entries(th, kind="ask")[0]["text"] == "Which book first?"
    assert ts.mandate.get(th)["health"]["health"] == "needs_you"
    with pytest.raises(Validation):
        ts.mandate.answer(th, a["id"], "Some other book")                             # must be one of the options
    out = ts.mandate.answer(th, a["id"], "Rustlings")
    assert out["state"] == "answered" and out["answer"] == "Rustlings"
    assert ts.entries(th, kind="answer")[0]["text"] == "Rustlings" and ts.mandate.get(th)["health"]["health"] == "moving"
    with pytest.raises(Validation):
        ts.mandate.answer(th, a["id"], "Rust Book")                                   # already settled


def test_a_free_text_ask_takes_any_answer(ts, th):
    a = ts.mandate.ask(th, "What is your deadline?")
    assert ts.mandate.answer(th, a["id"], "end of January")["answer"] == "end of January"


def test_unanswered_asks_default_or_expire(ts, th, clock):
    d = ts.mandate.ask(th, "Weekly or daily?", options=["daily", "weekly"], default="weekly", expires_at="2026-12-03T09:00:00+00:00")
    e = ts.mandate.ask(th, "Anything else?", expires_at="2026-12-03T09:00:00+00:00")
    later = ts.mandate.ask(th, "Later one", expires_at="2026-12-20T09:00:00+00:00")
    assert ts.mandate.settle() == []                                                  # nothing is due yet
    clock.advance(days=3)
    done = ts.mandate.settle()
    assert {(x["id"], x["state"]) for x in done} == {(d["id"], "defaulted"), (e["id"], "expired")}
    by_id = {a["id"]: a for a in ts.mandate.get(th)["asks"]}
    assert by_id[d["id"]]["answer"] == "weekly" and by_id[later["id"]]["state"] == "open"
    sys_entries = [x for x in ts.entries(th, kind="answer") if x["author"] == "system"]
    assert len(sys_entries) == 2 and ts.verify(th)["ok"]
    assert ts.mandate.settle() == []


# ---- health ------------------------------------------------------------------------------------------------------------------

def test_health_is_only_for_a_pursued_open_thread(ts, th):
    assert ts.mandate.health(th)["health"] == "moving"
    ts.transition(th, "park")
    assert ts.mandate.health(th)["health"] is None
    ts.transition(th, "unpark")
    ts.transition(th, "resolve", resolution="kept")
    assert ts.mandate.health(th)["health"] is None


def test_a_thread_with_no_moves_drifts_after_two_cadences(ts, th, clock):
    ts.mandate.configure(th, cadence="daily")
    clock.advance(hours=47)
    assert ts.mandate.health(th)["health"] == "moving"
    clock.advance(hours=2)
    h = ts.mandate.health(th)
    assert h["health"] == "drifting" and "no move" in h["reason"]
    s = ts.mandate.add_step(th, "Do something")
    ts.mandate.update_step(th, s["id"], state="done")
    assert ts.mandate.health(th)["health"] == "moving"


def test_cadence_off_never_drifts_by_time_but_noop_wakes_do(ts, th, clock):
    clock.advance(days=60)
    assert ts.mandate.health(th)["health"] == "moving"
    ts.mandate.set_wake(th, noop_streak=3)
    assert ts.mandate.health(th)["health"] == "drifting" and ts.mandate.get(th)["noop_streak"] == 3
    ts.mandate.set_wake(th, next_wake_at="2026-12-09T09:00:00+00:00", noop_streak=0)
    assert ts.mandate.get(th)["next_wake_at"] == "2026-12-09T09:00:00+00:00" and ts.mandate.health(th)["health"] == "moving"


def test_a_step_that_failed_twice_blocks_the_thread(ts, th):
    s = ts.mandate.add_step(th, "Deploy it", owner="kai")
    ts.mandate.update_step(th, s["id"], fail=True)
    assert ts.mandate.health(th)["health"] == "moving"
    ts.mandate.update_step(th, s["id"], fail=True)
    h = ts.mandate.health(th)
    assert h["health"] == "blocked" and "Deploy it" in h["reason"]
    ts.mandate.update_step(th, s["id"], state="dropped")
    assert ts.mandate.health(th)["health"] == "moving"


def test_an_exhausted_weekly_budget_blocks_the_thread(ts, th, ledger):
    ts.mandate.configure(th, budget_week=1.0)
    ledger.record("claude", "m", "plan", 10, 10, external=True, cost_usd=0.6, thread="T-1")
    assert ts.mandate.health(th)["health"] == "moving"
    ledger.record("claude", "m", "plan", 10, 10, external=True, cost_usd=0.6, thread="T-1")
    h = ts.mandate.health(th)
    assert h["health"] == "blocked" and "budget" in h["reason"]
    ts.mandate.configure(th, budget_week=5.0)
    assert ts.mandate.health(th)["health"] == "moving"


def test_a_degraded_tool_blocks_and_an_ask_outranks_blocked(ts, th):
    assert ts.mandate.health(th, degraded="browser")["health"] == "blocked"
    ts.mandate.ask(th, "Need a decision")
    assert ts.mandate.health(th, degraded="browser")["health"] == "needs_you"


def test_momentum_counts_moves_in_the_last_two_weeks(ts, th, clock):
    s = ts.mandate.add_step(th, "x")
    ts.mandate.update_step(th, s["id"], state="running")
    ts.mandate.update_step(th, s["id"], state="done")
    assert ts.mandate.health(th)["momentum"] == 2
    clock.advance(days=15)
    assert ts.mandate.health(th)["momentum"] == 0
