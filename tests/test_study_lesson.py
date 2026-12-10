"""PST-14, PST-45 / ST-4: lesson validation (templates, citations, caps), repair, failure, duplicates."""
import copy

import pytest
from tests._study_fakes import CURRICULUM, FakeGateway, lesson_json

from kai.errors import BudgetStop
from kai.store import Store
from kai.study.curriculum import build_curriculum
from kai.study.lesson import LessonWriter, duplicate_overlap, fix_cites, lesson_words, recap_of, validate_lesson
from kai.study.llm import Meter, StudyLLM
from kai.study.store import StudyStore


def test_template_sections_enforced():
    les, hard, soft = validate_lesson(lesson_json(), "technical", {1})
    assert les and not hard and not soft and len(les["sections"]) == 7
    assert [s["id"] for s in les["sections"]][:3] == ["why-it-matters", "core-idea", "how-it-works"]
    few, hard, _ = validate_lesson(lesson_json(n_sections=3), "technical", set())
    assert few is None and "usable sections" in hard[0]
    noex = lesson_json()
    noex["sections"] = [s for s in noex["sections"] if s["id"] != "try"]
    les, hard, soft = validate_lesson(noex, "technical", set())
    assert les and not hard and any("exercise" in p for p in soft)
    norecap = lesson_json()
    norecap["sections"] = norecap["sections"][:-1]
    assert any("Recap" in p for p in validate_lesson(norecap, "technical", set())[2])


def test_invalid_block_dropped_not_lesson():
    d = lesson_json()
    d["sections"][1]["blocks"] = [{"type": "markdown", "text": ""}, {"type": "script", "text": "alert(1)"}, {"type": "markdown", "text": "Kept."}, "junk"]
    les, hard, _ = validate_lesson(d, "technical", set())
    assert not hard and [b["type"] for b in les["sections"][1]["blocks"]] == ["markdown", "markdown"]      # unknown type with text is repaired into markdown, junk is dropped
    assert les["sections"][1]["blocks"][0]["text"] == "alert(1)" or les["sections"][1]["blocks"][-1]["text"] == "Kept."


def test_source_ids_must_exist():
    assert fix_cites("A [1] fact [4] and [2].", {1, 2}) == "A [1] fact  and [2]."
    d = lesson_json(cite=9)
    d["sections"][-1]["blocks"][0]["items"][0]["cite"] = [1, 9]
    les, _, _ = validate_lesson(d, "technical", {1})
    assert "[9]" not in les["sections"][0]["blocks"][0]["text"]
    assert les["sections"][-1]["blocks"][0]["items"][0]["cite"] == [1]
    d2 = lesson_json()
    d2["sections"][-1]["blocks"][0]["items"][0]["cite"] = [7]
    assert "cite" not in validate_lesson(d2, "technical", {1})[0]["sections"][-1]["blocks"][0]["items"][0]


def test_image_requests_are_collected_not_rendered_and_capped():
    d = lesson_json()
    d["sections"][0]["blocks"].append({"type": "image", "prompt": "a bridge joining two boxes", "alt": "bridge", "caption": "c"})
    d["sections"][1]["blocks"].append({"type": "image", "prompt": "second picture", "alt": "x"})
    les, _, _ = validate_lesson(d, "technical", set())
    assert len(les["image_requests"]) == 1 and les["image_requests"][0]["section"] == "why-it-matters"
    assert all(b["type"] != "image" for s in les["sections"] for b in s["blocks"])


def test_long_prose_is_a_soft_problem_and_prose_block_becomes_markdown():
    d = lesson_json()
    d["sections"][1]["blocks"] = [{"type": "markdown", "text": "word " * 600}]   # PR-05: the cap is now 460 words
    assert any("words of prose" in p for p in validate_lesson(d, "technical", set())[2])
    d["sections"][1]["blocks"] = [{"type": "prose", "sections": [{"heading": "h", "text": "Hello there"}]}]
    assert validate_lesson(d, "technical", set())[0]["sections"][1]["blocks"][0] == {"type": "markdown", "text": "Hello there"}


def test_recap_and_duplicate_detection():
    les, _, _ = validate_lesson(lesson_json(), "technical", set())
    les["title"] = "T"
    assert "Bridge is the default" in recap_of(les) and "first lesson" in recap_of(None)
    assert lesson_words(les) > 20
    para = "A bridge network joins containers on one host so that they can reach each other by name without any port publishing at all."
    a = {"sections": [{"blocks": [{"type": "markdown", "text": para}]}]}
    b = {"sections": [{"blocks": [{"type": "markdown", "text": para + "\n\nSomething brand new and long enough to count as a paragraph in this check."}]}]}
    assert duplicate_overlap(b, [a]) == 0.5 and duplicate_overlap(a, []) == 0.0


async def course(tmp_path, script):
    ss = StudyStore(Store(tmp_path / "s.db"))
    cid = ss.create_course("Docker networking", "Docker networking", "technical", "beginner")
    src = ss.add_source(cid, "https://docs.example.com/a", "A")
    for t in ("Bridge networks join containers on a host.", "Ports are published with -p.", "DNS names resolve inside user networks."):
        ss.add_note(cid, src, None, t)
    gw = FakeGateway({"study_curriculum": CURRICULUM, **script})
    await build_curriculum(StudyLLM(gw), ss, cid, subject="Docker networking", mode="technical", level="beginner", lang="en", goal="g", hours=0, max_lessons=24)
    return ss, cid, gw


async def test_writer_saves_a_ready_lesson_with_words_and_time(tmp_path):
    ss, cid, gw = await course(tmp_path, {"study_lesson": lesson_json(cite=1)})
    lid = ss.list_lessons(cid)[0]["id"]
    out = await LessonWriter(StudyLLM(gw), ss).write(cid, lid)
    assert out["status"] == "ready" and out["words"] > 20 and out["time_min"] >= 8 and out["version"] == 1 and len(out["sections"]) == 7
    call = next(c for c in gw.calls if c["kind"] == "study_lesson")
    assert call["tier"] == "claude" and call["feature"] == "study" and "What is a container network" in call["prompt"]


async def test_one_repair_attempt_then_best_is_kept(tmp_path):
    bad = lesson_json()
    bad["sections"] = [s for s in bad["sections"] if s["id"] != "try"]
    ss, cid, gw = await course(tmp_path, {"study_lesson": [bad, lesson_json()]})
    lid = ss.list_lessons(cid)[0]["id"]
    out = await LessonWriter(StudyLLM(gw), ss).write(cid, lid)
    assert gw.kinds().count("study_lesson") == 2 and "exercise" in gw.calls[-1]["prompt"] and out["status"] == "ready"
    assert any(b["type"] == "exercise" for s in out["sections"] for b in s["blocks"])
    ss2, cid2, gw2 = await course(tmp_path / "b" if False else tmp_path, {"study_lesson": bad})
    out2 = await LessonWriter(StudyLLM(gw2), ss2).write(cid2, ss2.list_lessons(cid2)[0]["id"])
    assert out2["status"] == "ready"                  # soft problems after the repair try: accepted, not failed


async def test_unusable_lesson_is_failed_with_a_reason(tmp_path):
    ss, cid, gw = await course(tmp_path, {"study_lesson": "no json here"})
    lid = ss.list_lessons(cid)[0]["id"]
    out = await LessonWriter(StudyLLM(gw), ss).write(cid, lid)
    assert out["status"] == "failed" and out["error"] and out["sections"] == []
    assert {c["tier"] for c in gw.calls if c["kind"] == "study_lesson"} == {"claude", "local"}


async def test_spending_limit_leaves_the_lesson_todo_and_propagates(tmp_path):
    ss, cid, gw = await course(tmp_path, {"study_lesson": lesson_json()})
    lid = ss.list_lessons(cid)[0]["id"]
    with pytest.raises(BudgetStop):
        await LessonWriter(StudyLLM(gw), ss).write(cid, lid, meter=Meter(cap=0.001, spent=1.0))
    assert ss.get_lesson(lid)["status"] == "todo"


async def test_second_lesson_sees_the_first_ones_recap(tmp_path):
    ss, cid, gw = await course(tmp_path, {"study_lesson": lesson_json()})
    w = LessonWriter(StudyLLM(gw), ss)
    ls = ss.list_lessons(cid)
    await w.write(cid, ls[0]["id"])
    await w.write(cid, ls[1]["id"])
    assert "Bridge is the default" in [c for c in gw.calls if c["kind"] == "study_lesson"][1]["prompt"]


async def test_unsupported_lesson_is_told_not_to_cite(tmp_path):
    cur = copy.deepcopy(CURRICULUM)
    ss, cid, gw = await course(tmp_path, {"study_lesson": lesson_json()})
    lid = ss.list_lessons(cid)[2]["id"]
    ss.conn.execute("update study_lesson set note_ids='[]', general=1 where id=?", (lid,))
    await LessonWriter(StudyLLM(gw), ss).write(cid, lid)
    # PR-05: a lesson with no assigned notes leans on the closest course notes instead of "general knowledge"
    assert "Research notes for this lesson" in gw.calls[-1]["prompt"] and cur
    for n in ss.list_notes(cid):
        ss.conn.execute("delete from study_note where id=?", (n["id"],))
    await LessonWriter(StudyLLM(gw), ss).write(cid, lid)
    assert "do not cite" in gw.calls[-1]["prompt"]                 # nothing to lean on: it says so and does not cite


async def test_cross_lesson_duplicate_detected(tmp_path):
    para = "A bridge network joins containers on one host so that they can reach each other by name without any port publishing at all."
    same = lesson_json()
    same["sections"][1]["blocks"] = [{"type": "markdown", "text": para}]
    fresh = lesson_json()
    fresh["sections"][1]["blocks"] = [{"type": "markdown", "text": "Ports are published with the -p flag, which maps a host port onto a port inside the container for outside clients."}]
    fresh2 = lesson_json()
    fresh2["sections"][1]["blocks"] = [{"type": "markdown", "text": "Overlay networks span several hosts, which is why swarm clusters use them to let services on different machines talk."}]
    ss, cid, gw = await course(tmp_path, {"study_lesson": [same, same, fresh, fresh2]})
    w = LessonWriter(StudyLLM(gw), ss)
    ls = ss.list_lessons(cid)
    await w.write(cid, ls[0]["id"])
    await w.write(cid, ls[1]["id"])                                   # repeats lesson 1 in both tries: kept, but it was asked to change
    calls = [c for c in gw.calls if c["kind"] == "study_lesson"]
    assert len(calls) == 3 and "repeat earlier lessons" not in calls[1]["prompt"] and "repeat earlier lessons" in calls[2]["prompt"]
    assert ss.get_lesson(ls[1]["id"])["status"] == "ready"
    await w.write(cid, ls[2]["id"])
    calls = [c for c in gw.calls if c["kind"] == "study_lesson"]
    assert len(calls) == 4 and "repeat earlier lessons" not in calls[3]["prompt"]


async def test_bn_lesson_keeps_code_and_terms(tmp_path):
    ss, cid, gw = await course(tmp_path, {"study_lesson": lesson_json()})
    ss.update_course(cid, lang="bn")
    out = await LessonWriter(StudyLLM(gw), ss).write(cid, ss.list_lessons(cid)[0]["id"])
    prompt = next(c["prompt"] for c in gw.calls if c["kind"] == "study_lesson")
    assert "Bengali" in prompt and "keep code and technical names in English" in prompt
    code = next(b for s in out["sections"] for b in s["blocks"] if b["type"] == "code")
    assert code["text"] == "print('hello network')"


def test_reading_level_long_sentences_are_a_soft_problem_for_beginners_only():
    long = " ".join(["This sentence keeps going with many extra words so that a brand new learner would struggle to hold it all in mind at once while also trying to remember what the previous clause said about networks and bridges and ports and names and addresses and routes."] * 3)
    d = lesson_json()
    d["sections"][1]["blocks"] = [{"type": "markdown", "text": long}]
    assert any("Sentences average" in p for p in validate_lesson(d, "technical", set(), "beginner")[2])
    assert not any("Sentences average" in p for p in validate_lesson(d, "technical", set(), "advanced")[2])
    assert not any("Sentences average" in p for p in validate_lesson(lesson_json(), "technical", set(), "beginner")[2])


def test_image_request_keeps_a_source_number_only_when_the_lesson_was_given_that_source():
    d = lesson_json()
    d["sections"][0]["blocks"].append({"type": "image", "prompt": "a bridge", "alt": "b", "from_source": 2})
    assert validate_lesson(d, "technical", {2})[0]["image_requests"][0]["from_source"] == 2
    assert validate_lesson(d, "technical", {1})[0]["image_requests"][0]["from_source"] == 0
