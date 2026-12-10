import json

import pytest

from kai.skills import SkillError, SkillLibrary, hash_embed


def make(root, name, desc, status="active", body="# steps\n1. do it\n"):
    d = root / "skills" / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}", encoding="utf-8")
    (d / "meta.json").write_text(json.dumps(
        {"version": 1, "status": status, "uses": 0, "success_rate": 0.0, "source": "hand"}), encoding="utf-8")


@pytest.fixture
def lib(tmp_path):
    make(tmp_path, "android-dark-mode", "add dark mode theme to android compose app")
    make(tmp_path, "android-test-run", "run android unit tests and lint on emulator")
    make(tmp_path, "python-refactor", "refactor python module and run pytest")
    make(tmp_path, "draft-thing", "add dark mode theme android draft", status="draft")
    return SkillLibrary(tmp_path, embed=hash_embed)


def test_list_returns_only_active(lib):
    names = [s["name"] for s in lib.list_skills("dark mode android theme")]
    assert "draft-thing" not in names
    assert names[0] == "android-dark-mode"


def test_top_k_limit(lib):
    assert len(lib.list_skills("android", k=2)) == 2


def test_load_skill_includes_lessons(lib, tmp_path):
    (tmp_path / "lessons").mkdir()
    (tmp_path / "lessons" / "l1.md").write_text(
        "---\nskill: android-test-run\n---\nAlways start emulator first.", encoding="utf-8")
    text = lib.load_skill("android-test-run")
    assert "do it" in text and "Known pitfalls" in text and "start emulator" in text


def test_load_draft_refused(lib):
    with pytest.raises(SkillError):
        lib.load_skill("draft-thing")


def test_load_unknown(lib):
    with pytest.raises(SkillError):
        lib.load_skill("nope")


def test_path_traversal_blocked(lib):
    with pytest.raises(SkillError):
        lib.load_skill("../../etc")


def test_record_use_updates_meta(lib, tmp_path):
    lib.record_use("android-dark-mode", success=True)
    lib.record_use("android-dark-mode", success=False)
    m = json.loads((tmp_path / "skills/android-dark-mode/meta.json").read_text(encoding="utf-8"))
    assert m["uses"] == 2 and m["success_rate"] == 0.5 and m["last_used"]


def test_retire_low_success(lib, tmp_path):
    for _ in range(10):
        lib.record_use("python-refactor", success=False)
    assert "python-refactor" in lib.retire_candidates()
    lib.retire("python-refactor")
    assert "python-refactor" not in [s["name"] for s in lib.list_skills("python refactor")]


def test_hash_embed_deterministic():
    assert hash_embed("a b c") == hash_embed("a b c")


# ---- PSK-01: status model and honest verification
def test_add_skill_status_param(tmp_path):
    lib = SkillLibrary(tmp_path, embed=hash_embed)
    lib.add_skill("drafty", "---\ndescription: x\n---\nbody\n", status="draft")
    assert lib._meta("drafty")["status"] == "draft"
    with pytest.raises(SkillError):
        lib.load_skill("drafty")


def test_add_skill_rejects_unknown_status(tmp_path):
    lib = SkillLibrary(tmp_path, embed=hash_embed)
    with pytest.raises(SkillError):
        lib.add_skill("bad", "---\ndescription: x\n---\nbody\n", status="weird")


def test_set_status_validates_and_disabled_is_not_listed(tmp_path):
    lib = SkillLibrary(tmp_path, embed=hash_embed)
    lib.add_skill("one", "---\ndescription: dark mode theme\n---\nbody\n")
    lib.set_status("one", "disabled")
    assert lib._meta("one")["status"] == "disabled"
    assert lib.list_skills("dark mode theme") == []
    with pytest.raises(SkillError):
        lib.set_status("one", "bogus")


def test_test_run_sandbox_offline_is_unverified(tmp_path):
    lib = SkillLibrary(tmp_path, embed=hash_embed)
    lib.add_skill("codey", "---\ndescription: x\n---\n```python\nprint(1)\n```\n", kind="code_sandbox")
    res = lib.test_run("codey", computer=None)
    assert res["ok"] is False
    assert res["reason"] == "unverified"
    assert res["sandbox"] is False
