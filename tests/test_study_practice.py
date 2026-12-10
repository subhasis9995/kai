"""PST-50, PST-51, PST-54 / ST-3.6, ST-9: quiz and card generation rules, SM-2 scheduling, scoring and mastery."""
import datetime

import pytest
from tests._study_fakes import CURRICULUM, FakeGateway, lesson_json

from kai.errors import Conflict, NotFound
from kai.store import Store
from kai.study.curriculum import build_curriculum
from kai.study.lesson import LessonWriter
from kai.study.llm import StudyLLM
from kai.study.practice import Practice, grade_card, validate_practice
from kai.study.store import StudyStore

NOW = datetime.datetime(2026, 10, 9, 12, 0, tzinfo=datetime.UTC)


def q(**kw):
    base = {"lesson": 1, "question": "Which network type is the default for containers on one host?", "options": ["bridge", "overlay", "macvlan", "none"], "answer": 0,
            "why": "Docker attaches containers to the bridge network unless told otherwise."}
    return {**base, **kw}


def card(**kw):
    return {**{"lesson": 1, "front": "Default network driver?", "back": "bridge"}, **kw}


def test_answer_not_in_stem():
    got = validate_practice({"questions": [q(), q(question="The bridge network is the default, which one is it called?")], "cards": [card()]}, 2)
    assert len(got["questions"]) == 1 and got["questions"][0]["question"].startswith("Which network")


def test_question_rules():
    bad = [q(options=["a", "a", "b", "c"]), q(answer=7), q(options=["only", "two"][:2] + ["x"], answer=5), q(why=""), q(lesson=9), q(question="short"), "junk", q(answer="x")]
    assert validate_practice({"questions": bad, "cards": []}, 2) is None
    assert validate_practice({"questions": [q(), q()], "cards": []}, 2)["questions"] and len(validate_practice({"questions": [q(), q()]}, 2)["questions"]) == 1   # duplicates dropped
    got = validate_practice({"questions": [q()], "cards": [card(), card(), card(front="Port flag?", back="-p"), card(lesson=0), card(front="x", back="y")]}, 2)
    assert [c["front"] for c in got["cards"]] == ["Default network driver?", "Port flag?"]
    assert validate_practice("nope", 2) is None and validate_practice({}, 2) is None


def stored_card(**kw):
    return {"ease": 2.5, "interval_days": 0, "reps": 0, "lapses": 0, **kw}


def test_sm2_intervals():
    g = lambda c, grade: grade_card(c, grade, NOW)   # noqa: E731
    first = g(stored_card(), "good")
    assert first["interval_days"] == 1 and first["reps"] == 1 and first["due"].startswith("2026-10-10")
    second = g({**stored_card(), **first}, "good")
    assert second["interval_days"] == 3 and second["reps"] == 2
    third = g({**stored_card(), **second}, "good")
    assert third["interval_days"] == round(3 * 2.5) and third["reps"] == 3
    again = g({**stored_card(), **third}, "again")
    assert again["reps"] == 0 and again["lapses"] == 1 and again["interval_days"] == 0 and again["ease"] == 2.3 and again["due"].startswith("2026-10-09T12:10")
    assert g(stored_card(), "easy")["interval_days"] == 3 and g(stored_card(), "easy")["ease"] == 2.65
    assert g(stored_card(interval_days=10, reps=3), "hard")["interval_days"] == 12 and g(stored_card(ease=1.3), "again")["ease"] == 1.3
    with pytest.raises(ValueError):
        g(stored_card(), "meh")


async def course(tmp_path, practice=None):
    ss = StudyStore(Store(tmp_path / "s.db"))
    cid = ss.create_course("Docker", "Docker networking", "technical", "beginner")
    gw = FakeGateway({"study_curriculum": CURRICULUM, "study_lesson": lesson_json(), "study_quiz": practice or {"questions": [q(), q(lesson=2, question="How do you publish a port to the host machine?", options=["-p", "-v", "-e", "-d"], why="The -p flag maps ports.")],
                                                                                                                   "cards": [card(), card(lesson=2, front="Publish a port flag?", back="-p")]}})
    await build_curriculum(StudyLLM(gw), ss, cid, subject="Docker networking", mode="technical", level="beginner", lang="en", goal="", hours=0, max_lessons=24)
    w = LessonWriter(StudyLLM(gw), ss)
    for les in ss.list_lessons(cid):
        await w.write(cid, les["id"])
    return ss, cid, gw, Practice(StudyLLM(gw), ss)


async def test_each_question_links_a_real_lesson(tmp_path):
    ss, cid, gw, pr = await course(tmp_path)
    mid = ss.list_modules(cid)[0]["id"]
    out = await pr.make(cid, mid)
    assert out == {"questions": 2, "cards": 2}
    ids = {x["id"] for x in ss.list_lessons(cid, module=mid)}
    assert {x["lesson"] for x in ss.list_quiz(cid, module=mid)} <= ids and {c["lesson"] for c in ss.list_cards(cid)} <= ids
    prompt = next(c["prompt"] for c in gw.calls if c["kind"] == "study_quiz")
    assert "What is a container network" in prompt and "Bridge networks" in prompt and "In practice" not in prompt      # only this module's lessons
    assert gw.calls[-1]["tier"] == "local"
    await pr.make(cid, mid)                                       # regenerating replaces, never piles up
    assert len(ss.list_quiz(cid, module=mid)) == 2 and len(ss.list_cards(cid)) == 2


async def test_make_is_quiet_when_the_model_gives_nothing_or_no_lesson_is_ready(tmp_path):
    ss, cid, gw, pr = await course(tmp_path, practice="garbage")
    assert await pr.make(cid, ss.list_modules(cid)[0]["id"]) == {"questions": 0, "cards": 0}
    empty = StudyStore(Store(tmp_path / "e.db"))
    c2 = empty.create_course("x", "x", "general", "beginner")
    m2 = empty.add_module(c2, 0, "M", "")
    assert await Practice(StudyLLM(gw), empty).make(c2, m2) == {"questions": 0, "cards": 0}


async def test_quiz_hides_answers_until_submitted_and_scoring_saves_lesson_scores(tmp_path):
    ss, cid, _, pr = await course(tmp_path)
    mid = ss.list_modules(cid)[0]["id"]
    await pr.make(cid, mid)
    shown = pr.quiz(cid, mid)
    assert len(shown) == 2 and all("answer" not in x and "why" not in x for x in shown)
    assert "answer" in pr.quiz(cid, mid, with_answers=True)[0]
    q1, q2 = shown[0]["id"], shown[1]["id"]
    res = pr.submit(cid, {q1: 0, q2: 3})
    assert res["correct"] == 1 and res["total"] == 2 and res["score"] == 0.5 and res["results"][1]["correct"] is False and res["results"][0]["why"]
    assert ss.get_progress(cid)[shown[0]["lesson"]]["quiz_score"] == 1.0 and ss.get_progress(cid)[shown[1]["lesson"]]["quiz_score"] == 0.0
    with pytest.raises(NotFound):
        pr.submit(cid, {"nope": 1})
    with pytest.raises(Conflict):
        pr.submit(cid, {q1: "left"})


async def test_due_list_orders_by_due_and_grading_moves_cards(tmp_path):
    ss, cid, _, pr = await course(tmp_path)
    await pr.make(cid, ss.list_modules(cid)[0]["id"])
    now = datetime.datetime.now(datetime.UTC)                     # cards are created due "now", so the clock must be the real one
    due = pr.due(cid, now=now + datetime.timedelta(minutes=1))
    assert len(due) == 2
    pr.grade(due[0]["id"], "good", now=now)
    assert [c["id"] for c in pr.due(cid, now=now + datetime.timedelta(hours=1))] == [due[1]["id"]]
    assert len(pr.due(cid, now=now + datetime.timedelta(days=2))) == 2
    with pytest.raises(Conflict):
        pr.grade(due[0]["id"], "meh")


async def test_weak_lessons_ranked(tmp_path):
    ss, cid, _, pr = await course(tmp_path)
    ls = ss.list_lessons(cid)
    assert pr.weak_lessons(cid) == []                       # no signal yet
    ss.save_progress(cid, ls[0]["id"], quiz_score=0.2)
    ss.save_progress(cid, ls[1]["id"], quiz_score=0.5)
    ss.save_progress(cid, ls[2]["id"], quiz_score=0.95)
    weak = pr.weak_lessons(cid)
    assert [w["lesson"] for w in weak] == [ls[0]["id"], ls[1]["id"]] and weak[0]["mastery"] < weak[1]["mastery"]
