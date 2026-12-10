"""RunStore (PC-19/C-R1): the generic `agent_run` persistence + task-supervision layer that
`browser/runs.py` (and later routine/chat/desktop adapters) build on."""
from kai.runs import ACTIVE, RESUMABLE, RunStore
from kai.store import Store


def test_creates_agent_run_table_with_kind_column(tmp_path):
    st = Store(tmp_path / "d.db")
    RunStore(st)
    cols = {r[1] for r in st.conn.execute("pragma table_info(agent_run)")}
    assert {"id", "goal", "status", "kind", "history", "trace", "created", "updated"} <= cols


def test_create_get_roundtrip(tmp_path):
    st = Store(tmp_path / "d.db")
    rs = RunStore(st)
    rid = rs.create("routine", "water the plants")
    got = rs.get(rid)
    assert got["kind"] == "routine" and got["goal"] == "water the plants" and got["status"] == "running"
    assert got["history"] == [] and got["trace"] == []


def test_list_filters_by_kind(tmp_path):
    st = Store(tmp_path / "d.db")
    rs = RunStore(st)
    b = rs.create("browser", "look something up")
    r = rs.create("routine", "water the plants")
    c = rs.create("chat", "help me plan a trip")
    all_ids = {row["id"] for row in rs.list()}
    assert all_ids == {b, r, c}
    assert [row["id"] for row in rs.list(kind="routine")] == [r]
    assert [row["id"] for row in rs.list(kind="browser")] == [b]


def test_list_summary_drops_history_and_trace(tmp_path):
    st = Store(tmp_path / "d.db")
    rs = RunStore(st)
    rid = rs.create("chat", "goal")
    rs.update(rid, history=["a"], trace=[{"step": 1}])
    summary = rs.list(kind="chat")[0]
    assert "history" not in summary and "trace" not in summary
    full = rs.get(rid)
    assert full["history"] == ["a"] and full["trace"] == [{"step": 1}]


def test_update_bumps_updated_and_publishes_to_bus_topic_named_after_kind(tmp_path):
    st = Store(tmp_path / "d.db")
    published = []
    bus = type("Bus", (), {"publish": lambda self, topic, payload: published.append((topic, payload))})()
    rs = RunStore(st, bus=bus)
    rid = rs.create("desktop", "goal")
    rs.update(rid, status="done", final="ok")
    assert rs.get(rid)["status"] == "done"
    assert published and published[-1][0] == "desktop" and published[-1][1]["id"] == rid


def test_active_and_resumable_tuples_exported():
    assert ACTIVE == ("running",)
    assert set(RESUMABLE) == {"awaiting_review", "needs_user", "paused", "stalled", "max_steps"}


def test_migrates_legacy_browser_run_table_into_agent_run(tmp_path):
    st = Store(tmp_path / "d.db")
    st.conn.executescript("""
        create table if not exists browser_run(
          id text primary key, goal text not null, status text not null, final text not null default '',
          history text not null default '[]', session_id text, review_id text, reason text not null default '',
          kind text not null default '', steps integer not null default 0, escalated integer not null default 0,
          tainted integer not null default 0, taint_sources text not null default '[]',
          trace text not null default '[]',
          created text not null, updated text not null);
    """)
    with st.conn:
        st.conn.execute(
            "insert into browser_run(id,goal,status,history,session_id,review_id,reason,kind,steps,escalated,"
            "tainted,taint_sources,trace,created,updated) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("legacy1", "an old goal", "done", "[]", None, None, "", "", 3, 0, 0, "[]", "[]",
             "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
    rs = RunStore(st)
    got = rs.get("legacy1")
    assert got["kind"] == "browser" and got["goal"] == "an old goal" and got["status"] == "done"
    # the old table is not dropped: migration is additive/safe, never destructive
    assert st.conn.execute("select count(*) from browser_run").fetchone()[0] == 1
