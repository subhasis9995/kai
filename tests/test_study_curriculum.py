"""PST-13 / ST-3.3: the curriculum validator and the stage that stores the outline."""
import pytest
from tests._study_fakes import CURRICULUM, FakeGateway

from kai.errors import BadOutput
from kai.store import Store
from kai.study.curriculum import build_curriculum, lesson_count, target_lessons, validate_curriculum
from kai.study.llm import StudyLLM
from kai.study.store import StudyStore


def plan(**over):
    d = {**CURRICULUM}
    d.update(over)
    return d


def test_validator_rejects_empty_module_and_dupes():
    bad = plan(modules=[{"title": "Alpha", "lessons": []},
                        {"title": "Beta", "lessons": [{"title": "Same", "goal": "g"}, {"title": "same", "goal": "g"}, {"title": "x", "goal": "g"}]},
                        {"title": "beta", "lessons": [{"title": "Other", "goal": "g"}]}])
    got = validate_curriculum(bad, [], 20)
    assert [m["title"] for m in got["modules"]] == ["Beta"] and [x["title"] for x in got["modules"][0]["lessons"]] == ["Same"]
    assert validate_curriculum({"title": "T", "modules": []}, [], 20) is None
    assert validate_curriculum("nope", [], 20) is None
    assert validate_curriculum(plan(title=""), [], 20) is None


def test_unsupported_lesson_marked_general_and_unknown_notes_dropped():
    d = plan(modules=[{"title": "Mod", "lessons": [{"title": "Supported", "goal": "g", "notes": ["n1", "n99"]}, {"title": "Unsupported", "goal": "g", "notes": ["n99"]}]}])
    les = validate_curriculum(d, ["n1", "n2"], 20)["modules"][0]["lessons"]
    assert les[0]["notes"] == ["n1"] and les[0]["general"] is False and les[1]["notes"] == [] and les[1]["general"] is True


def test_size_follows_level_time_and_cap():
    assert target_lessons("beginner", 0, 24) > target_lessons("advanced", 0, 24)
    assert target_lessons("beginner", 1, 24) < target_lessons("beginner", 4, 24)
    assert target_lessons("beginner", 100, 10) == 10
    many = plan(modules=[{"title": f"M{i}", "lessons": [{"title": f"L{i}-{j}", "goal": "g"} for j in range(6)]} for i in range(8)])
    assert lesson_count(validate_curriculum(many, [], 7)) == 7


async def test_stage_stores_modules_lessons_and_links_notes(tmp_path):
    ss = StudyStore(Store(tmp_path / "s.db"))
    cid = ss.create_course("Docker networking", "Docker networking", "technical", "beginner")
    src = ss.add_source(cid, "https://docs.example.com/a", "A")
    for t in ("Bridge networks join containers on a host.", "Ports are published with -p.", "DNS names resolve inside user networks."):
        ss.add_note(cid, src, None, t)
    cur = plan(modules=[{"title": "Basics", "summary": "s", "lessons": [{"title": "Bridges", "goal": "g", "minutes": 9, "notes": ["n1", "n3"]}, {"title": "Ports", "goal": "g", "notes": ["n2"]}]},
                        {"title": "Practice", "summary": "s", "lessons": [{"title": "Debugging", "goal": "g", "notes": ["n3"]}, {"title": "Recap project", "goal": "g"}]}])
    gw = FakeGateway({"study_curriculum": cur})
    out = await build_curriculum(StudyLLM(gw), ss, cid, subject="Docker networking", mode="technical", level="beginner", lang="en", goal="g", hours=0, max_lessons=24)
    assert lesson_count(out) == 4 and gw.calls[0]["feature"] == "study" and gw.calls[0]["ref"] == cid
    c = ss.get_course(cid)
    assert c["summary"] and c["objectives"] and c["outline"]["modules"][0]["lessons"] == ["Bridges", "Ports"]
    mods = ss.list_modules(cid)
    assert [m["title"] for m in mods] == ["Basics", "Practice"]
    les = ss.list_lessons(cid)
    assert [x["title"] for x in les] == ["Bridges", "Ports", "Debugging", "Recap project"]
    assert les[0]["time_min"] == 9 and len(les[0]["note_ids"]) == 2 and les[3]["general"] == 1 and les[1]["general"] == 0
    notes = {n["text"][:6]: n["module"] for n in ss.list_notes(cid)}
    assert notes["Ports "] == mods[0]["id"] and notes["DNS na"] is None        # n3 serves two modules, so it is shared


async def test_stage_raises_plain_error_when_no_plan(tmp_path):
    ss = StudyStore(Store(tmp_path / "s.db"))
    cid = ss.create_course("X", "X", "general", "beginner")
    gw = FakeGateway({"study_curriculum": "garbage"})
    with pytest.raises(BadOutput) as e:
        await build_curriculum(StudyLLM(gw), ss, cid, subject="X", mode="general", level="beginner", lang="en", goal="", hours=0, max_lessons=24)
    assert "plan this course" in e.value.message
    assert ss.list_modules(cid) == []
