"""PTR-12 (THR-2, THR-8): ThreadStore owns the `note` and `goal` facets of a thread and maps the thread's state onto their old status words,
so every existing reader (goals brief, note lists, search, executive, ideas) stays correct while the thread is the one write path."""
import pytest

from kai.audit import Audit
from kai.errors import NotFound, Validation
from kai.store import Store
from kai.threads.brief import threads_brief
from kai.threads.store import ThreadStore


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "f.db")


@pytest.fixture
def ts(st):
    return ThreadStore(st, Audit(st))


def _note(st, tid):
    r = st.conn.execute("select * from note where thread_id=?", (tid,)).fetchone()
    return dict(r) if r else None


def _goal(st, tid):
    r = st.conn.execute("select * from goal where thread_id=?", (tid,)).fetchone()
    return dict(r) if r else None


# ---- creation ------------------------------------------------------------------------------------------------------------------

def test_every_thread_gets_a_note_facet_with_the_users_text(st, ts):
    t = ts.create("Read KIP-429", "cooperative rebalancing", urls=["https://k.org"], tags=["kafka"], source="voice", pinned=True,
                  session="chat-1", do_on="2026-12-05")
    n = _note(st, t["id"])
    assert (n["title"], n["body"], n["source"], n["pinned"], n["session"], n["do_on"]) == ("Read KIP-429", "cooperative rebalancing", "voice", 1, "chat-1", "2026-12-05")
    assert t["facets"] == {"note": n["id"], "goal": None}
    got = ts.note(t["id"])
    assert got["urls"] == ["https://k.org"] and got["tags"] == ["kafka"] and got["thread_id"] == t["id"] and got["kind"]
    assert ts.entries(t["id"])[0]["text"] == "cooperative rebalancing"


def test_a_capture_with_no_text_has_an_empty_body_and_the_title_as_the_entry(st, ts):
    t = ts.create("Just a title")
    assert _note(st, t["id"])["body"] == "" and ts.entries(t["id"])[0]["text"] == "Just a title"


def test_a_failed_facet_write_leaves_no_thread_behind(st, ts, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(ts.notes, "add_note", boom)
    with pytest.raises(RuntimeError):
        ts.create("x")
    assert ts.list(include_resolved=True) == [] and st.conn.execute("select count(*) n from thread_entry").fetchone()["n"] == 0


# ---- pursue creates the goal facet ---------------------------------------------------------------------------------------------

def test_pursue_creates_one_goal_facet_and_it_is_reused(st, ts):
    t = ts.create("Learn Rust", "async and tokio")
    p = ts.transition(t["id"], "pursue", outcome="Ship a small async service")
    g = _goal(st, t["id"])
    assert (g["title"], g["outcome"], g["status"]) == ("Learn Rust", "Ship a small async service", "active") and p["facets"]["goal"] == g["id"]
    ts.transition(t["id"], "park")
    ts.transition(t["id"], "unpark")
    ts.transition(t["id"], "stop")
    ts.transition(t["id"], "pursue")
    assert st.conn.execute("select count(*) n from goal where thread_id=?", (t["id"],)).fetchone()["n"] == 1


def test_a_long_title_is_cut_for_the_goal_facet_only(st, ts):
    t = ts.create("G" * 200)
    ts.transition(t["id"], "pursue")
    assert len(_goal(st, t["id"])["title"]) == 120 and len(_note(st, t["id"])["title"]) == 200 and ts.get(t["id"])["title"] == "G" * 200


# ---- status mapping --------------------------------------------------------------------------------------------------------------

def test_state_maps_onto_note_and_goal_status(st, ts):
    t = ts.create("Learn Rust")
    tid = t["id"]
    ts.transition(tid, "pursue")
    assert (_note(st, tid)["status"], _goal(st, tid)["status"]) == ("open", "active")
    ts.transition(tid, "park")
    assert (_note(st, tid)["status"], _goal(st, tid)["status"]) == ("open", "paused")
    ts.transition(tid, "unpark")
    ts.transition(tid, "resolve", resolution="done")
    n = _note(st, tid)
    assert (n["status"], _goal(st, tid)["status"]) == ("done", "completed") and n["done_at"]
    ts.transition(tid, "reopen")
    n = _note(st, tid)
    assert (n["status"], n["done_at"], _goal(st, tid)["status"]) == ("open", "", "active")
    for res in ("kept", "dropped"):
        ts.transition(tid, "resolve", resolution=res)
        assert (_note(st, tid)["status"], _goal(st, tid)["status"]) == ("archived", "archived")
        ts.transition(tid, "reopen")
    ts.transition(tid, "stop")
    assert _goal(st, tid)["status"] == "paused"                   # the mandate is kept but is not an active goal any more
    ts.transition(tid, "pursue")
    assert _goal(st, tid)["status"] == "active"


def test_a_note_with_a_running_job_reads_in_progress_and_returns_to_it(st, ts):
    t = ts.create("Write the blog")
    ts.set_job_link(t["id"], "blog_1", "blog")
    assert _note(st, t["id"])["status"] == "in_progress"
    ts.transition(t["id"], "park")
    assert _note(st, t["id"])["status"] == "in_progress"
    ts.transition(t["id"], "resolve", resolution="done")
    assert _note(st, t["id"])["status"] == "done"
    ts.transition(t["id"], "reopen")
    assert _note(st, t["id"])["status"] == "in_progress"


def test_a_thread_without_a_goal_facet_keeps_working_through_every_transition(st, ts):
    t = ts.create("Just a note")
    for action, kw in (("shape", {}), ("park", {}), ("unpark", {}), ("resolve", {"resolution": "kept"}), ("reopen", {})):
        ts.transition(t["id"], action, **kw)
    assert _goal(st, t["id"]) is None and _note(st, t["id"])["status"] == "open"


def test_existing_readers_see_the_right_things(st, ts):
    t = ts.create("Run a marathon")
    assert "[pursued" not in threads_brief(st.conn, "")                                      # a captured note is not a pursuit
    ts.transition(t["id"], "pursue")
    assert "Run a marathon [pursued" in threads_brief(st.conn, "")
    ts.transition(t["id"], "park")
    assert threads_brief(st.conn, "") == ""
    ts.transition(t["id"], "unpark")
    ts.transition(t["id"], "resolve", resolution="done")
    assert threads_brief(st.conn, "") == ""
    assert [n["title"] for n in ts.notes.list_notes(status="done")] == ["Run a marathon"]


def test_renaming_a_thread_renames_its_facets(st, ts):
    t = ts.create("Old")
    ts.transition(t["id"], "pursue")
    ts.update(t["id"], title="N" * 200)
    assert _note(st, t["id"])["title"] == "N" * 200 and _goal(st, t["id"])["title"] == "N" * 120


# ---- facet setters --------------------------------------------------------------------------------------------------------------

def test_set_job_link_records_the_job_on_the_note_and_the_timeline(st, ts):
    t = ts.create("Study Kafka")
    ts.update(t["id"], title="Study Kafka")                                    # no-op, keeps rev at 1
    with st.conn:
        st.conn.execute("update thread set pending='study' where id=?", (t["id"],))
    ts.set_job_link(t["id"], "course_9", "study", session="chat-3")
    n = _note(st, t["id"])
    assert (n["linked_job_id"], n["linked_job_kind"], n["status"]) == ("course_9", "study", "in_progress")
    assert ts.get(t["id"])["pending"] == ""
    e = ts.entries(t["id"], kind="link")[0]
    assert e["refs"] == {"job": "course_9", "job_kind": "study"} and e["session"] == "chat-3"
    assert ts.verify(t["id"])["ok"] and ts.get(t["id"])["rev"] == 1


def test_set_google_link(st, ts):
    t = ts.create("Call the bank")
    ts.set_google_link(t["id"], "gtask_42")
    assert ts.note(t["id"])["google_task_id"] == "gtask_42"
    assert ts.entries(t["id"], kind="link")[0]["refs"] == {"google_task": "gtask_42"}


def test_update_note_records_each_changed_field_and_nothing_else(st, ts):
    t = ts.create("Idea", "first draft", tags=["a"])
    n = ts.update_note(t["id"], body="second draft", tags=["a", "b"], pinned=True, urls=["https://x.org"], do_on="2026-12-09", kind="research")
    assert (n["body"], n["tags"], n["pinned"], n["urls"], n["do_on"], n["kind"]) == ("second draft", ["a", "b"], 1, ["https://x.org"], "2026-12-09", "research")
    edits = {e["refs"]["field"]: e for e in ts.entries(t["id"], kind="edit")}
    assert set(edits) == {"body", "tags", "pinned", "urls", "do_on", "kind"}
    assert edits["tags"]["refs"]["before"] == ["a"] and edits["tags"]["refs"]["after"] == ["a", "b"] and edits["tags"]["undo"] == {"set": {"tags": ["a"]}}
    assert edits["body"]["undo"] == {"set": {"body": "first draft"}} and "before" not in edits["body"]["refs"]     # long text is not copied into refs
    n_edits = len(ts.entries(t["id"], kind="edit"))
    ts.update_note(t["id"], body="second draft", tags=["a", "b"])                                                   # nothing changed
    assert len(ts.entries(t["id"], kind="edit")) == n_edits and ts.get(t["id"])["rev"] == 1 and ts.verify(t["id"])["ok"]


def test_update_note_validates(st, ts):
    t = ts.create("x")
    for kw in ({"urls": "https://x.org"}, {"tags": "a"}, {"kind": "poetry"}, {"do_on": "tomorrow"}, {"body": "y" * 20_001}):
        with pytest.raises(Validation):
            ts.update_note(t["id"], **kw)


def test_note_of_an_unknown_thread(ts):
    with pytest.raises(NotFound):
        ts.note("T-9")


# ---- reconcile ------------------------------------------------------------------------------------------------------------------

def test_check_facets_finds_and_repairs_drift(st, ts):
    a = ts.create("A")
    b = ts.create("B")
    ts.transition(b["id"], "pursue")
    assert ts.check_facets() == []
    with st.conn:
        st.conn.execute("update note set status='done' where thread_id=?", (a["id"],))
        st.conn.execute("update goal set status='completed' where thread_id=?", (b["id"],))
        st.conn.execute("delete from note where thread_id=?", (b["id"],))
    drift = ts.check_facets()
    assert {(d["ref"], d["facet"], d["field"]) for d in drift} == {("T-1", "note", "status"), ("T-2", "goal", "status"), ("T-2", "note", "missing")}
    assert len(ts.check_facets(fix=True)) == 3 and ts.check_facets() == []
    assert _note(st, a["id"])["status"] == "open" and _goal(st, b["id"])["status"] == "active" and _note(st, b["id"])["title"] == "B"
