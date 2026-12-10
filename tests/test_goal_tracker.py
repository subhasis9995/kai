"""C-T7: GoalTracker writes task links into the shared `goal_link` table (the one PE-06/07/09's Goals
UI actually reads) instead of an orphaned `goal_task` table, migrates any pre-existing `goal_task`
rows on startup, and auto-aligns tasks to goals by embedding similarity instead of shared vocabulary."""
import pytest

from kai.goal_tracker import ALIGN_MIN_SIM, GoalTracker
from kai.store import Store


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "d.db")


def mk(st, embed=None):
    return GoalTracker(st, embed=embed)


# ---- basic goal CRUD -------------------------------------------------------
def test_create_and_list_goals(st):
    gt = mk(st)
    gid = gt.create_goal("Ship the report", "quarterly numbers")
    rows = gt.list_goals(status="active")
    assert len(rows) == 1 and rows[0]["id"] == gid and rows[0]["title"] == "Ship the report"


# ---- link_task writes into the SHARED goal_link table ----------------------
def test_link_task_writes_into_shared_goal_link_table(st):
    gt = mk(st)
    gid = gt.create_goal("Reporting")
    gt.link_task(gid, 42)
    row = st.conn.execute("select goal_id, kind, ref from goal_link where goal_id=?", (gid,)).fetchone()
    assert row is not None
    assert (row["goal_id"], row["kind"], row["ref"]) == (gid, "task", "42")
    # goal_task must not exist any more (or never existed) - nothing should write there
    assert st.conn.execute(
        "select 1 from sqlite_master where type='table' and name='goal_task'").fetchone() is None


def test_link_task_is_idempotent(st):
    gt = mk(st)
    gid = gt.create_goal("Reporting")
    gt.link_task(gid, 42)
    gt.link_task(gid, 42)  # must not raise (INSERT OR IGNORE) or duplicate
    rows = st.conn.execute("select * from goal_link where goal_id=? and kind='task'", (gid,)).fetchall()
    assert len(rows) == 1


# ---- migration from the old goal_task table --------------------------------
def test_ensure_schema_migrates_existing_goal_task_rows_and_drops_the_table(tmp_path):
    st = Store(tmp_path / "legacy.db")
    # Simulate a database from before C-T7: goal + goal_task, no GoalTracker involved yet.
    with st.conn:
        st.conn.execute("""CREATE TABLE goal (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                            description TEXT DEFAULT '', status TEXT DEFAULT 'active', progress REAL DEFAULT 0.0,
                            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        st.conn.execute("""CREATE TABLE goal_task (goal_id INTEGER NOT NULL, task_id INTEGER NOT NULL,
                            weight REAL DEFAULT 1.0, PRIMARY KEY(goal_id, task_id))""")
        st.conn.execute("insert into goal(title, created_at, updated_at) values('Legacy Goal', 'x', 'x')")
        st.conn.execute("insert into goal_task(goal_id, task_id, weight) values(1, 7, 1.0)")

    gt = GoalTracker(st)  # construction runs ensure_schema -> migration

    assert st.conn.execute(
        "select 1 from sqlite_master where type='table' and name='goal_task'").fetchone() is None
    row = st.conn.execute("select goal_id, kind, ref from goal_link").fetchone()
    assert (row["goal_id"], row["kind"], row["ref"]) == (1, "task", "7")
    summary = gt.goal_summary(1)
    assert summary["tasks"][0]["task_id"] == 7


# ---- auto_align_task uses embedding similarity, not shared words ----------
def _fake_embed(text):
    """Deterministic 2D embedding: 'billing' -> (1,0), 'weather' -> (0,1), anything else -> (0.5,0.5)."""
    t = text.lower()
    if "billing" in t:
        return "test", [1.0, 0.0]
    if "weather" in t:
        return "test", [0.0, 1.0]
    return "test", [0.5, 0.5]


def test_auto_align_task_links_to_the_semantically_closest_goal(st):
    gt = mk(st, embed=_fake_embed)
    billing_goal = gt.create_goal("Billing", "invoices and payments")
    gt.create_goal("Weather", "forecast and climate")

    aligned = gt.auto_align_task(101, "Fix the billing invoice bug")
    assert aligned == billing_goal
    row = st.conn.execute("select ref from goal_link where goal_id=? and kind='task'", (billing_goal,)).fetchone()
    assert row["ref"] == "101"


def test_auto_align_task_above_the_floor_links(tmp_path):
    """Cosine ~0.643 (50 degrees off-axis) clears ALIGN_MIN_SIM=0.62 and links."""
    import math
    angle = math.radians(50)

    def embed(text):
        return ("test", [1.0, 0.0]) if "goal" in text.lower() else ("test", [math.cos(angle), math.sin(angle)])

    gt = GoalTracker(Store(tmp_path / "above.db"), embed=embed)
    gid = gt.create_goal("goal topic")
    assert math.cos(angle) >= ALIGN_MIN_SIM
    assert gt.auto_align_task(1, "task about something related") == gid


def test_auto_align_task_below_the_floor_does_not_link(tmp_path):
    """Cosine ~0.342 (70 degrees off-axis) falls below ALIGN_MIN_SIM=0.62 and must not link."""
    import math
    angle = math.radians(70)

    def embed(text):
        return ("test", [1.0, 0.0]) if "goal" in text.lower() else ("test", [math.cos(angle), math.sin(angle)])

    gt = GoalTracker(Store(tmp_path / "below.db"), embed=embed)
    gt.create_goal("goal topic")
    assert math.cos(angle) < ALIGN_MIN_SIM
    assert gt.auto_align_task(1, "task about something unrelated") is None


def test_auto_align_task_no_active_goals_returns_none(st):
    gt = mk(st, embed=_fake_embed)
    assert gt.auto_align_task(1, "anything") is None


def test_auto_align_task_blank_message_returns_none(st):
    gt = mk(st, embed=_fake_embed)
    gt.create_goal("Billing")
    assert gt.auto_align_task(1, "   ") is None


# ---- update_progress over goal_link ----------------------------------------
def test_update_progress_over_shared_goal_link_table(st):
    gt = mk(st)
    gid = gt.create_goal("Reporting")
    with st.conn:
        st.conn.execute("insert into task(channel, sender, message, status, created_at) values('cli','me','a','Done','x')")
        st.conn.execute("insert into task(channel, sender, message, status, created_at) values('cli','me','b','Running','x')")
    gt.link_task(gid, 1)
    gt.link_task(gid, 2)

    progress = gt.update_progress(gid)
    assert progress == 0.5
    goal = gt.list_goals()[0]
    assert goal["progress"] == 0.5 and goal["status"] == "active"


def test_update_progress_completes_goal_when_all_tasks_done(st):
    gt = mk(st)
    gid = gt.create_goal("Reporting")
    with st.conn:
        st.conn.execute("insert into task(channel, sender, message, status, created_at) values('cli','me','a','Done','x')")
    gt.link_task(gid, 1)
    assert gt.update_progress(gid) == 1.0
    assert gt.list_goals()[0]["status"] == "completed"


def test_update_progress_no_links_returns_zero(st):
    gt = mk(st)
    gid = gt.create_goal("Reporting")
    assert gt.update_progress(gid) == 0.0
