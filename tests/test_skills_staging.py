"""PSK-03: staged edits (live version keeps serving), trash/restore/purge, and a candidate overlay on the catalog."""
import datetime

import pytest

from kai.onebrain.catalog import Catalog, skill_card_from_text
from kai.skills import SkillError, SkillLibrary

V1 = "---\ndescription: summarise standup notes\nexamples: standup summary\n---\n1. read notes\n"
V2 = V1 + "2. list blockers\n"


@pytest.fixture
def lib(tmp_path):
    lib = SkillLibrary(tmp_path)
    lib.add_skill("standup", V1)
    return lib


def test_stage_keeps_live_version_serving(lib):
    lib.stage("standup", V2)
    assert "blockers" not in lib.read_skill("standup")
    assert "blockers" in lib.pending_text("standup")
    assert lib._meta("standup")["version"] == 1


def test_promote_pending_bumps_version_and_clears(lib):
    lib.stage("standup", V2)
    v = lib.promote_pending("standup", modified_by="chat")
    assert v == 2 and "blockers" in lib.read_skill("standup")
    assert lib.pending_text("standup") is None
    assert (lib.skills_dir / "standup" / "history" / "v1.md").exists()


def test_discard_pending(lib):
    lib.stage("standup", V2)
    lib.discard_pending("standup")
    assert lib.pending_text("standup") is None
    assert "blockers" not in lib.read_skill("standup")


def test_promote_without_pending_errors(lib):
    with pytest.raises(SkillError):
        lib.promote_pending("standup")


def test_pending_folder_is_not_a_skill(lib):
    lib.stage("standup", V2)
    assert [s["name"] for s in lib.all_skills()] == ["standup"]


def test_delete_moves_to_trash_and_restore_brings_it_back(lib):
    lib.delete_skill("standup")
    assert lib.all_skills() == []
    with pytest.raises(SkillError):
        lib.read_skill("standup")
    assert (lib.skills_dir / ".trash").exists()
    assert [t["name"] for t in lib.list_trash()] == ["standup"]
    lib.restore_skill("standup")
    assert lib.read_skill("standup") == V1
    assert lib.list_trash() == []


def test_restore_refuses_when_name_is_taken(lib):
    lib.delete_skill("standup")
    lib.add_skill("standup", V2)
    with pytest.raises(SkillError):
        lib.restore_skill("standup")


def test_restore_unknown(lib):
    with pytest.raises(SkillError):
        lib.restore_skill("nope")


def test_delete_unknown_and_traversal(lib):
    with pytest.raises(SkillError):
        lib.delete_skill("nope")
    with pytest.raises(SkillError):
        lib.delete_skill("../x")
    with pytest.raises(SkillError):
        lib.restore_skill("../x")


def test_purge_trash_removes_only_old(lib, tmp_path):
    lib.add_skill("other", V1)
    lib.delete_skill("standup")
    lib.delete_skill("other")
    old = next(p for p in (lib.skills_dir / ".trash").iterdir() if p.name.startswith("standup-"))
    stamp = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=40)).strftime("%Y%m%dT%H%M%S%f")
    old.rename(old.with_name(f"standup-{stamp}"))
    assert lib.purge_trash(days=30) == 1
    assert [t["name"] for t in lib.list_trash()] == ["other"]


def test_delete_notifies_listeners(lib):
    calls = []
    lib.subscribe(lambda: calls.append(1))
    lib.delete_skill("standup")
    lib.restore_skill("standup")
    assert len(calls) == 2


def test_with_candidate_adds_a_card_without_touching_the_original(lib):
    cat = Catalog.build(skills_dir=lib.skills_dir)
    cand = skill_card_from_text("mailer", "---\ndescription: draft mail replies\n---\n1. draft\n", status="draft")
    assert cand.healthy is False
    over = cat.with_candidate(cand, healthy=True)
    assert over.get("skill:mailer").healthy is True
    assert cat.get("skill:mailer") is None
    assert over.get("skill:standup") is not None


def test_with_candidate_replaces_an_existing_skill_card(lib):
    cat = Catalog.build(skills_dir=lib.skills_dir)
    cand = skill_card_from_text("standup", V2, status="active")
    over = cat.with_candidate(cand)
    assert "blockers" in over.get("skill:standup").body
    assert "blockers" not in cat.get("skill:standup").body


def test_purge_keeps_a_just_deleted_skill_even_if_its_files_are_old(lib):
    import os
    past = (datetime.datetime.now() - datetime.timedelta(days=400)).timestamp()
    os.utime(lib.skills_dir / "standup", (past, past))
    lib.delete_skill("standup")
    assert lib.purge_trash(days=30) == 0
    assert [t["name"] for t in lib.list_trash()] == ["standup"]
