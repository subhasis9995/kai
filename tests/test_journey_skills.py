from pathlib import Path

from kai.onebrain.journey import NO_SKILL_SHAPES, JourneyStore, propose_skills
from kai.store import Store


def test_compose_step_journeys_never_produce_skill_candidate(tmp_path):
    st = Store(tmp_path / "t.db")
    js = JourneyStore(st)

    # 3 good compose journeys with capability "step"
    for i in range(3):
        jid = js.start(origin="chat", query=f"step task {i}", shape="compose", capabilities=["step"])
        js.finish(jid, "done")

    candidates = js.skill_candidates(min_success=3)
    assert candidates == [], "compose journeys must never produce skill candidates"


def test_loop_web_search_read_page_produces_skill_candidate(tmp_path):
    st = Store(tmp_path / "t.db")
    js = JourneyStore(st)

    # 3 good loop journeys with web_search and read_page
    for i in range(3):
        jid = js.start(origin="chat", query=f"research query {i}", shape="loop", capabilities=["web_search", "read_page"])
        js.finish(jid, "done")

    candidates = js.skill_candidates(min_success=3)
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand["shape"] == "loop"
    assert sorted(cand["capabilities"]) == ["read_page", "web_search"]
    assert len(cand["examples"]) == 3


def test_no_skill_shapes_are_all_filtered_out(tmp_path):
    st = Store(tmp_path / "t.db")
    js = JourneyStore(st)

    for shape in NO_SKILL_SHAPES:
        for i in range(3):
            jid = js.start(origin="chat", query=f"{shape} {i}", shape=shape, capabilities=["step", "tool_a"])
            js.finish(jid, "done")

    candidates = js.skill_candidates(min_success=3)
    assert candidates == []


def test_journeys_with_empty_capabilities_produce_no_candidate(tmp_path):
    st = Store(tmp_path / "t.db")
    js = JourneyStore(st)

    # 3 good loop journeys with empty capabilities
    for i in range(3):
        jid = js.start(origin="chat", query=f"loop without tools {i}", shape="loop", capabilities=[])
        js.finish(jid, "done")

    candidates = js.skill_candidates(min_success=3)
    assert candidates == []


def test_propose_skills_proposes_valid_candidate(tmp_path):
    st = Store(tmp_path / "t.db")
    js = JourneyStore(st)
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()

    for i in range(3):
        jid = js.start(origin="chat", query=f"query {i}", shape="loop", capabilities=["web_search"])
        js.finish(jid, "done")

    made = propose_skills(js, st, skills_dir)
    assert len(made) == 1
    assert made[0] == "learned-loop-web-search"
    assert (skills_dir / "learned-loop-web-search" / "SKILL.md").exists()


def test_learned_compose_step_folder_is_gone():
    repo_root = Path(__file__).resolve().parent.parent
    compose_step_dir = repo_root / "src" / "ai" / "skills" / "learned-compose-step"
    assert not compose_step_dir.exists(), f"{compose_step_dir} must not exist"


def test_migration_cleans_legacy_skill_row(tmp_path):
    db_file = tmp_path / "legacy.db"
    st = Store(db_file)
    with st.conn:
        st.conn.execute("insert into skill(name, status) values('learned-compose-step', 'draft')")
    row = st.conn.execute("select name from skill where name='learned-compose-step'").fetchone()
    assert row is not None

    # Trigger migration
    st._migrate()
    cleaned = st.conn.execute("select name from skill where name='learned-compose-step'").fetchone()
    assert cleaned is None
