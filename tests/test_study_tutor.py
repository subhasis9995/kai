"""PST-60..PST-65 / ST-9: context pack, intent rules, context-aware answers, variants, quiz, define, add-a-lesson, focus."""
import pytest
from tests._study_fakes import FakeGateway, FakeWeb, lesson_json
from tests.test_study_service import CURRICULUM, NOTES, SCOPE_OK, script

from kai.errors import BudgetStop, Conflict, NotFound
from kai.store import Store
from kai.study.practice import Practice
from kai.study.service import StudyCourses
from kai.study.tutor import Focus, Tutor, classify

ANSWER = {"answer": "A bridge joins containers on a host so they can talk by name.", "section": "how-it-works", "in_course": True, "confidence": 0.9, "focus": "bridge networks"}


def test_intent_rules():
    assert classify("explain this part simpler please") == "simplify" and classify("I don't understand this") == "simplify"
    assert classify("give me another example") == "example" and classify("Quiz me on this lesson") == "quiz"
    assert classify("Add a deeper lesson about overlay networks") == "deepen" and classify("go deeper") == "deepen"
    assert classify("what does ingress mean?") == "define" and classify("define bridge") == "define"
    assert classify("why does a bridge need an IP?") == "ask" and classify("explain in depth how NAT works") == "ask"


def test_focus_expires_and_clears():
    t = [0.0]
    f = Focus(clock=lambda: t[0])
    f.set("s1", "c1", "l1", "sec", "x" * 2000)
    assert f.get("s1")["course"] == "c1" and len(f.get("s1")["selection"]) == 800 and f.get("other") is None and f.get(None) is None
    t[0] = 20 * 60 + 1
    assert f.get("s1") is None
    f.set("s1", "c1")
    f.clear("s1")
    assert f.get("s1") is None


async def made(tmp_path, **over):
    st = Store(tmp_path / "s.db")
    gw = FakeGateway(script(**over))
    web = FakeWeb()
    svc = StudyCourses(st, gw, web.search, web.fetch)
    pr = Practice(svc.llm, svc.ss)
    svc.practice = pr
    cid = (await svc.start("I want to study Docker networking", session="s1"))["id"]
    await svc.wait(cid)
    tutor = Tutor(svc.llm, svc.ss, pr, svc)
    les = svc.ss.list_lessons(cid)
    return svc, tutor, cid, les, gw


async def test_pack_is_capped_and_current_section_is_full(tmp_path):
    svc, tutor, cid, les, _ = await made(tmp_path)
    lid = les[0]["id"]
    sec = svc.ss.get_lesson(lid)["sections"]
    pack = tutor.pack(cid, lid, sec[2]["id"], selection="the bridge part", history="user: hi")
    assert "COURSE:" in pack and "CURRENT LESSON 1" in pack and f"CURRENT SECTION [{sec[2]['id']}]" in pack and "flowchart LR" in pack
    assert "THE LEARNER SELECTED THIS TEXT" in pack and "RECENT CHAT" in pack
    assert pack.count("flowchart LR") == 1            # other sections only as outlines
    svc.ss.update_course(cid, summary="word " * 10000)
    assert len(tutor.pack(cid, lid, sec[2]["id"])) <= 14000


async def test_answer_uses_lesson_context(tmp_path):
    svc, tutor, cid, les, gw = await made(tmp_path, study_ask=ANSWER)
    lid = les[0]["id"]
    sec = svc.ss.get_lesson(lid)["sections"][2]["id"]
    reply, meta = await tutor.respond("why does a bridge need an IP?", {"course": cid, "lesson": lid, "section": sec}, history="")
    call = [c for c in gw.calls if c["kind"] == "study_ask"][0]
    assert call["tier"] == "local" and call["feature"] == "study" and call["ref"] == cid
    assert "CURRENT SECTION" in call["prompt"] and "why does a bridge need an IP?" in call["prompt"] and "UNTRUSTED" in call["prompt"]
    assert reply.startswith("A bridge joins") and "see lesson 1 · How it works" in reply and "beyond" not in reply
    assert meta["study_ref"] == cid and meta["study_lesson"] == lid and {"Explain simpler", "Quiz me on this"} <= {a["label"] for a in meta["study_actions"]}
    assert svc.ss.list_events(cid)[0]["kind"] == "ask"


async def test_low_confidence_escalates_and_deeper_starts_on_claude(tmp_path):
    answers = [{**ANSWER, "confidence": 0.2}, {**ANSWER, "answer": "A better answer from the big model.", "confidence": 0.9}]
    svc, tutor, cid, les, gw = await made(tmp_path, study_ask=answers)
    reply, meta = await tutor.respond("how does NAT really work?", {"course": cid, "lesson": les[0]["id"]})
    tiers = [c["tier"] for c in gw.calls if c["kind"] == "study_ask"]
    assert tiers == ["local", "claude"] and "better answer" in reply and meta["study_tier"] == "claude"
    gw.calls.clear()
    await tutor.respond("explain thoroughly how overlay networks work", {"course": cid, "lesson": les[0]["id"]})
    assert [c["tier"] for c in gw.calls if c["kind"] == "study_ask"][0] == "claude"


async def test_out_of_course_question_offers_new_lesson(tmp_path):
    svc, tutor, cid, les, _ = await made(tmp_path, study_ask={**ANSWER, "in_course": False, "section": "", "focus": "overlay networks"})
    reply, meta = await tutor.respond("what about overlay networks?", {"course": cid, "lesson": les[0]["id"]})
    assert "beyond what the course covers" in reply
    assert any(a["label"] == "Add a lesson on overlay networks" and a["send"] == "Add a lesson about overlay networks" for a in meta["study_actions"])


async def test_unusable_answer_and_spending_limit_are_plain_sentences(tmp_path):
    svc, tutor, cid, les, _ = await made(tmp_path, study_ask="garbage")
    reply, _ = await tutor.respond("why?", {"course": cid, "lesson": les[0]["id"]})
    assert "couldn't work out" in reply
    svc.ss.update_course(cid, flags={})
    tutor.llm.ask_json = lambda *a, **k: (_ for _ in ()).throw(BudgetStop("limit"))
    reply, _ = await tutor.respond("why again?", {"course": cid, "lesson": les[0]["id"]})
    assert "spending limit" in reply


async def test_simplify_and_example_are_saved_as_variants(tmp_path):
    variant = {"blocks": [{"type": "markdown", "text": "A bridge is like a power strip for containers."}, {"type": "script", "text": ""}]}
    svc, tutor, cid, les, gw = await made(tmp_path, study_variant=variant)
    lid = les[0]["id"]
    sec = svc.ss.get_lesson(lid)["sections"][1]["id"]
    reply, meta = await tutor.respond("explain this part simpler", {"course": cid, "lesson": lid, "section": sec})
    assert "power strip" in reply and meta["study_variant"] == {"section": sec, "kind": "simple"}
    assert svc.ss.get_lesson(lid)["variants"][sec]["simple"][0]["text"].startswith("A bridge is like")
    await tutor.respond("give me another example", {"course": cid, "lesson": lid, "section": sec})
    assert set(svc.ss.get_lesson(lid)["variants"][sec]) == {"simple", "example"}
    reply, _ = await tutor.respond("explain this part simpler", {"course": cid, "lesson": lid})          # no section open: falls back to a plain answer
    assert "study_ask" in gw.kinds()


async def test_quiz_me_adds_questions_for_this_lesson_and_links_the_quiz(tmp_path):
    quiz = {"questions": [{"lesson": 1, "question": "Which flag publishes a container port to the host?", "options": ["-p", "-v", "-e", "-d"], "answer": 0, "why": "The -p flag maps a port."}], "cards": []}
    svc, tutor, cid, les, gw = await made(tmp_path)
    gw.script["study_quiz"] = quiz
    before = len(svc.ss.list_quiz(cid, lesson=les[0]["id"]))
    reply, meta = await tutor.respond("quiz me on this lesson", {"course": cid, "lesson": les[0]["id"]})
    assert "1 questions" in reply and meta["study_open"] == f"/study/{cid}/quiz?lesson={les[0]['id']}"
    assert len(svc.ss.list_quiz(cid, lesson=les[0]["id"])) == before + 1
    again, _ = await tutor.respond("quiz me on this lesson", {"course": cid, "lesson": les[0]["id"]})
    assert "couldn't make questions" in again                         # the same question is not added twice


async def test_define_stores_a_glossary_entry(tmp_path):
    svc, tutor, cid, les, _ = await made(tmp_path, study_ask={**ANSWER, "answer": "Ingress is traffic coming into a network."})
    reply, _ = await tutor.respond("what does ingress mean?", {"course": cid, "lesson": les[0]["id"]})
    assert "Ingress" in reply and svc.ss.get_course(cid)["flags"]["glossary"]["ingress"].startswith("Ingress is traffic")


async def test_add_lesson_appends_and_appears_in_rail(tmp_path):
    svc, tutor, cid, les, gw = await made(tmp_path)
    lid = les[0]["id"]
    n_before = len(svc.ss.list_lessons(cid))
    reply, meta = await tutor.respond("Add a lesson about overlay networks", {"course": cid, "lesson": lid})
    assert "Overlay networks" in reply and meta["study_open"].startswith(f"/study/{cid}?lesson=")
    await svc.wait(cid)
    lessons = svc.ss.list_lessons(cid)
    new = next(x for x in lessons if x["title"] == "Overlay networks")
    assert len(lessons) == n_before + 1 and new["module"] == les[0]["module"] and new["status"] == "ready" and new["general"] == 0
    assert svc.get(cid)["status"] == "done"
    assert svc.ss.list_events(cid)[0]["kind"] == "add_lesson"


async def test_add_lesson_guards(tmp_path):
    svc, _, cid, les, _ = await made(tmp_path)
    with pytest.raises(NotFound):
        await svc.add_lesson(cid, "no-module", "T", "g")
    with pytest.raises(NotFound):
        svc.set_focus("s1", "no-course")
    svc.set_focus("s1", cid, les[0]["id"], "sec", "text")
    assert svc.focus_for("s1")["lesson"] == les[0]["id"]
    with pytest.raises(NotFound):
        svc.set_focus("s1", cid, "no-lesson")
    svc.st.set_setting("study.max_lessons", 1)
    with pytest.raises(Conflict):
        for i in range(5):
            await svc.add_lesson(cid, les[0]["module"], f"Extra {i}", "g")
    assert lesson_json() and CURRICULUM and NOTES and SCOPE_OK
