"""PTM-10: the skill folder library is parametrized by file name; `AgentLibrary` reuses it for AGENT.md."""
import pytest

from kai.skills import SkillError, SkillLibrary
from kai.teams.agents import AgentLibrary

pytestmark = pytest.mark.fast

TEXT = "---\ndescription: finds facts\n---\nYou are a careful researcher."


@pytest.fixture
def lib(tmp_path):
    return AgentLibrary(tmp_path)


def test_agent_library_lives_in_its_own_folder_with_agent_md(lib, tmp_path):
    lib.add_skill("researcher", TEXT)
    assert (tmp_path / "agents" / "researcher" / "AGENT.md").exists()
    assert not (tmp_path / "skills").exists()
    assert [s["name"] for s in lib.all_skills()] == ["researcher"]


def test_skill_library_is_unchanged(tmp_path):
    s = SkillLibrary(tmp_path)
    s.add_skill("standup", TEXT)
    assert (tmp_path / "skills" / "standup" / "SKILL.md").exists()
    with pytest.raises(SkillError, match="unknown skill"):
        s.read_skill("nope")


def test_agent_errors_name_the_agent(lib):
    with pytest.raises(SkillError, match="unknown agent"):
        lib.read_skill("nope")
    with pytest.raises(SkillError, match="invalid agent name"):
        lib.add_skill("../x", TEXT)


def test_stage_promote_history_trash_restore_and_record_use(lib):
    lib.add_skill("researcher", TEXT)
    lib.stage("researcher", TEXT + "\nAlso cite sources.")
    assert lib.pending_text("researcher").endswith("cite sources.")
    assert lib.read_skill("researcher") == TEXT            # the live version serves until promoted
    assert lib.promote_pending("researcher") == 2
    assert "cite sources" in lib.read_skill("researcher")
    assert [v["version"] for v in lib.list_versions("researcher")] == [2, 1]
    lib.record_use("researcher", True)
    lib.record_use("researcher", False)
    assert lib.all_skills()[0]["uses"] == 2
    stamp = lib.delete_skill("researcher")
    assert stamp.startswith("researcher-") and lib.all_skills() == []
    lib.restore_skill("researcher")
    assert [s["name"] for s in lib.all_skills()] == ["researcher"]


def test_change_listener_fires(lib):
    seen = []
    lib.subscribe(lambda: seen.append(1))
    lib.add_skill("a", TEXT)
    lib.disable_skill("a")
    assert len(seen) == 2
