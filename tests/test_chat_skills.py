import pytest

from kai.chat import ChatEngine
from kai.skills import SkillLibrary
from kai.store import Store

SK = "---\nname: demo\ndescription: demo skill\n---\nbody v1\n"


@pytest.fixture
def env(tmp_path):
    d = tmp_path / "skills" / "demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(SK, encoding="utf-8")
    (d / "meta.json").write_text('{"version":1,"status":"active","uses":0,"success_rate":1.0,"source":"hand"}')
    lib = SkillLibrary(tmp_path)
    eng = ChatEngine(Store(tmp_path / "k.db"), lambda k, p: "x", lambda q: [], skills=lib)
    return lib, eng


def say(eng, text):
    return eng.handle(text)[-1]["content"]


def test_list_skills(env):
    _, eng = env
    out = say(eng, "/skills")
    assert "1 skill" in out and "demo" in out and "active" in out


def test_show_skill(env):
    _, eng = env
    assert "body v1" in say(eng, "/skill demo")
    assert "unknown" in say(eng, "/skill nope").lower()


def test_edit_skill_saves_and_versions(env):
    lib, eng = env
    out = say(eng, "/skill edit demo\n---\nname: demo\ndescription: new desc\n---\nbody v2\n")
    assert "v2" in out
    assert "body v2" in lib.load_skill("demo")
    assert lib._meta("demo")["status"] == "active"
    assert (lib.skills_dir / "demo" / "history" / "v1.md").exists()


def test_add_skill_from_chat(env):
    lib, eng = env
    say(eng, "/skill add fresh\n---\nname: fresh\ndescription: new thing\n---\ndo it\n")
    assert "do it" in lib.load_skill("fresh")
    assert any(s["name"] == "fresh" for s in lib.all_skills())
    assert "exists" in say(eng, "/skill add fresh\nx").lower()


def test_add_bad_name_and_reload(env):
    _, eng = env
    assert "invalid" in say(eng, "/skill add ../x\nbody").lower()
    assert "reloaded" in say(eng, "/skills reload").lower()


def test_skill_status_toggle(env):
    lib, eng = env
    say(eng, "/skill disable demo")
    assert lib._meta("demo")["status"] == "disabled"
    say(eng, "/skill enable demo")
    assert lib._meta("demo")["status"] == "active"
