from kai.goal_tracker import GoalTracker
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def test_goal_tracker_lifecycle_and_progress(tmp_path):
    st = Store(tmp_path / "goals_test.db")
    cortex = MemoryCortex(st)
    tracker = GoalTracker(st, cortex=cortex)

    gid = tracker.create_goal("Build Desktop App", "Deliver Tauri + React desktop application")
    assert gid > 0

    # Create two tasks
    t1 = st.create_task("web", "user", "Configure Tauri 2 shell")
    t2 = st.create_task("web", "user", "Implement React single-page UI")

    tracker.link_task(gid, t1)
    tracker.link_task(gid, t2)

    # Initial progress
    prog0 = tracker.update_progress(gid)
    assert prog0 == 0.0

    # Complete first task
    st.transition(t1, "Planning")
    st.transition(t1, "Running")
    st.transition(t1, "Review")
    st.transition(t1, "Done")

    prog1 = tracker.update_progress(gid)
    assert prog1 == 0.5

    # Complete second task
    st.transition(t2, "Planning")
    st.transition(t2, "Running")
    st.transition(t2, "Review")
    st.transition(t2, "Done")

    prog2 = tracker.update_progress(gid)
    assert prog2 == 1.0

    summary = tracker.goal_summary(gid)
    assert summary["status"] == "completed"
    assert summary["progress"] == 1.0

    # Verify cortex recorded the milestone
    recalled = cortex.recall("Build Desktop App")
    assert len(recalled) >= 1
    assert "completed" in recalled[0]["object"].lower()


def test_goal_tracker_auto_alignment(tmp_path):
    st = Store(tmp_path / "goals_auto.db")
    tracker = GoalTracker(st)

    gid = tracker.create_goal("Grounding Research", "Research and benchmark search grounding engines")

    # Task text shares enough vocabulary with the goal's title+description that the DEFAULT offline
    # hash embedder (bag-of-words, no semantic understanding - see `skills.hash_embed`) actually clears
    # `ALIGN_MIN_SIM` (0.62): a wording that's clearly "about" the goal to a human but shares almost no
    # exact words (e.g. "Evaluate Google Grounding vs DuckDuckGo search API") scores ~0.33 under this
    # crude embedder and would never align - production always passes a real semantic `embed=` (see
    # `services.py`'s `GoalTracker(st, embed=memory.embed)`), so this default-embedder path is a fallback,
    # not the main path; this test proves the LOGIC (threshold + linking), not embedding quality.
    task_text = "Research and benchmark grounding engines for search"
    tid = st.create_task("web", "user", task_text)
    matched_gid = tracker.auto_align_task(tid, task_text)

    assert matched_gid == gid
    summary = tracker.goal_summary(gid)
    assert len(summary["tasks"]) == 1
    assert summary["tasks"][0]["task_id"] == tid
