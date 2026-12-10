"""PST-21, PST-24..PST-26, PST-60 / ST-9, ST-10: the tools, `/study` and plain words in chat, the answer to a waiting question, the in-lesson tutor, wiring."""
import dataclasses

import pytest
from tests._study_fakes import SCOPE_OK, FakeGateway, FakeWeb
from tests.test_study_service import script

from kai.audit import Audit
from kai.chat import ChatEngine
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.study.practice import Practice
from kai.study.service import StudyCourses
from kai.study.tools import on_study_finished, register_study_tools, reply_for, study_capability
from kai.study.tutor import Tutor
from kai.tools_registry import Risk, ToolRegistry, Untrusted


def build(st, **over):
    gw = FakeGateway(script(**over))
    web = FakeWeb()
    svc = StudyCourses(st, gw, web.search, web.fetch)
    svc.practice = Practice(svc.llm, svc.ss)
    svc.tutor = Tutor(svc.llm, svc.ss, svc.practice, svc)
    return svc, gw


@pytest.fixture
def stack(tmp_path):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    svc, gw = build(st)
    register_study_tools(reg, svc)
    return st, reg, ex, svc, gw


def chat_for(st, svc):
    chat = ChatEngine(st, llm=None, search=None)
    chat.study = svc
    svc.on_finish = lambda row: on_study_finished(chat, row)
    return chat


# ---- tools -------------------------------------------------------------------------------------------------------------

def test_tools_are_registered_with_the_right_risk(stack):
    st, reg, ex, svc, _ = stack
    by = {t.name: t for t in reg.list()}
    assert by["study_course"].effective({"request": "x"}).risk == Risk.WRITE_LOCAL and "network" in by["study_course"].tags
    assert by["study_open"].risk == Risk.READ and by["study_due"].risk == Risk.READ and by["study_open"].untrusted_output


def test_tool_degrades_honestly_when_the_probe_fails(tmp_path):
    reg = ToolRegistry()
    svc, _ = build(Store(tmp_path / "d.db"))
    names = register_study_tools(reg, svc, probe=lambda: False)
    assert "study_course" not in names and "study_course" in reg.degraded() and {"study_open", "study_due"} <= set(names)


async def test_tool_starts_a_course_and_open_and_due_read_it_back(stack):
    st, reg, ex, svc, _ = stack
    res = await ex.execute("study_course", {"request": "I want to study Docker networking"}, ctx=Ctx(actor="user", user_text="I want to study Docker networking"))
    assert res.status == "ok", res
    cid = res.value["course_id"]
    await svc.wait(cid)
    opened = await ex.execute("study_open", {"name": "docker"}, ctx=Ctx(actor="user", user_text="continue my docker course"))
    assert isinstance(opened.value, Untrusted) and "3/3 lessons written" in opened.value.text and f"/study/{cid}" in opened.value.text
    assert "No study course" in str((await ex.execute("study_open", {"name": "knitting"}, ctx=Ctx(actor="user", user_text="x"))).value)
    due = await ex.execute("study_due", {}, ctx=Ctx(actor="user", user_text="x"))
    assert due.value["due"] == 0


async def test_a_run_that_read_untrusted_text_cannot_start_a_course_unreviewed(stack):
    st, reg, ex, svc, _ = stack
    res = await ex.execute("study_course", {"request": "teach me secrets"}, ctx=Ctx(actor="agent", user_text="summarise this page", tainted=True))
    assert res.status in ("review", "denied") and svc.ss.list_courses() == []


# ---- chat --------------------------------------------------------------------------------------------------------------

async def test_study_command_starts_a_course_and_the_result_is_posted_back_into_the_same_chat(stack):
    st, reg, ex, svc, _ = stack
    chat = chat_for(st, svc)
    first = (await chat.handle("/study Docker networking", "s1"))[-1]
    cid = first["meta"]["study_course"]
    assert "Started your course" in first["content"] and first["meta"]["work"] == {"source": "study", "id": cid}
    await svc.wait(cid)
    msgs = await st.a.get_chat("s1")
    posted = [m for m in msgs if (m.get("meta") or {}).get("study_course") == cid and m["id"] != first["id"]]
    assert posted and "Docker Networking from Scratch" in posted[-1]["content"] and f"/study/{cid}" in posted[-1]["content"] and "3 lessons in 2 modules" in posted[-1]["content"]
    assert (await st.a.get_session("s1"))["unread"]


async def test_plain_words_reach_the_study_agent_without_a_slash(stack):
    st, reg, ex, svc, gw = stack
    chat = chat_for(st, svc)
    first = (await chat.handle("I want to study Docker networking", "s1"))[-1]
    assert first["meta"].get("study_course") and "Started your course" in first["content"]
    await svc.wait(first["meta"]["study_course"])


async def test_empty_command_explains_usage(stack):
    st, reg, ex, svc, _ = stack
    msgs = await chat_for(st, svc).handle("/study", "s1")
    assert "/study" in msgs[-1]["content"] and svc.ss.list_courses() == []


async def test_a_question_the_course_waits_on_is_answered_by_the_next_short_message(tmp_path):
    st = Store(tmp_path / "d.db")
    svc, gw = build(st, study_scope={"subject": "Stoicism", "mode": "", "level": "", "quick": False})
    chat = chat_for(st, svc)
    first = (await chat.handle("/study Stoicism", "s1"))[-1]
    assert "How should I teach" in first["content"] and "Plain-language overview" in first["content"] and first["meta"]["study_ask"]["items"]
    second = (await chat.handle("Plain-language overview", "s1"))[-1]
    cid = first["meta"]["study_course"]
    assert "Started your course" in second["content"]
    done = await svc.wait(cid)
    assert done["mode"] == "general" and done["status"] == "done"


async def test_a_costly_course_waits_for_yes(tmp_path):
    st = Store(tmp_path / "d.db")
    st.set_setting("study.confirm_usd", 0.5)
    svc, gw = build(st)
    chat = chat_for(st, svc)
    first = (await chat.handle("/study Docker networking", "s1"))[-1]
    assert "Reply **yes**" in first["content"] and "$" in first["content"]
    cid = first["meta"]["study_course"]
    second = (await chat.handle("yes", "s1"))[-1]
    assert "Started your course" in second["content"]
    await svc.wait(cid)


async def test_messages_while_a_lesson_is_open_go_to_the_tutor_not_the_web(stack):
    st, reg, ex, svc, gw = stack
    chat = chat_for(st, svc)
    cid = (await chat.handle("/study Docker networking", "s1"))[-1]["meta"]["study_course"]
    await svc.wait(cid)
    les = svc.ss.list_lessons(cid)[0]
    gw.script["study_ask"] = {"answer": "A bridge joins containers on one host.", "section": "", "in_course": True, "confidence": 0.9, "focus": "bridges"}
    svc.set_focus("s1", cid, les["id"], "how-it-works")
    reply = (await chat.handle("what is a bridge here?", "s1"))[-1]
    assert reply["content"].startswith("A bridge joins") and reply["meta"]["study_lesson"] == les["id"] and reply["meta"]["study_actions"]
    assert "study_ask" in gw.kinds()
    svc.focus.clear("s1")
    assert study_capability("explain this simpler") == "study_simplify" and study_capability("why?") == "study_ask" and study_capability("quiz me on this") == "study_quiz_me"


async def test_failed_course_is_posted_as_a_plain_sentence(tmp_path):
    st = Store(tmp_path / "d.db")
    svc, _ = build(st, study_curriculum="nonsense")
    chat = chat_for(st, svc)
    cid = (await chat.handle("/study Docker networking", "s1"))[-1]["meta"]["study_course"]
    await svc.wait(cid)
    last = (await st.a.get_chat("s1"))[-1]
    assert "could not finish" in last["content"].lower() and "plan this course" in last["content"]


def test_reply_for_covers_every_outcome():
    base = {"id": "c1", "status": "waiting", "subject": "Go", "title": "Go"}
    assert "already in progress" in reply_for({**base, "outcome": "existing"})[0]
    assert reply_for({**base, "outcome": "declined", "message": "quick"}) == ("quick", {})
    assert reply_for({**base, "outcome": "cancelled"})[0].startswith("OK")
    assert "What would you like to study" in reply_for({**base, "outcome": "asking", "questions": [{"id": "subject", "prompt": "What would you like to study?", "options": []}]})[0]
    assert "$1.80" in reply_for({**base, "outcome": "confirm", "estimate": 1.8})[0]


# ---- wiring ------------------------------------------------------------------------------------------------------------

def test_services_builds_the_study_service_and_registers_its_tools(tmp_path):
    from kai.config import load_config
    from kai.services import get_services

    svc = get_services(dataclasses.replace(load_config(), home=tmp_path), Store(tmp_path / "k.db"))
    assert getattr(svc, "study", None) is not None and svc.study.tutor is not None and svc.study.practice is not None and svc.study.assets is not None
    names = {t.name for t in svc.hands.registry.list()}
    assert {"study_open", "study_due"} <= names
    assert "study" in svc.work.sources()
    assert SCOPE_OK


async def test_quiz_me_tool_adds_questions_for_the_named_or_weakest_lesson_and_open_mentions_weak_spots(stack):
    st, reg, ex, svc, gw = stack
    cid = (await svc.start("I want to study Docker networking"))["id"]
    await svc.wait(cid)
    gw.script["study_quiz"] = {"questions": [{"lesson": 1, "question": "Which flag publishes a container port to the host machine?", "options": ["-p", "-v", "-e", "-d"], "answer": 0, "why": "The -p flag maps a port."}], "cards": []}
    lessons = svc.ss.list_lessons(cid)
    svc.ss.save_progress(cid, lessons[1]["id"], quiz_score=0.1)
    res = await ex.execute("study_quiz_me", {"name": "docker", "lesson": "publishing"}, ctx=Ctx(actor="user", user_text="quiz me on publishing ports in my docker course"))
    assert res.status == "ok" and isinstance(res.value, Untrusted) and f"/study/{cid}/quiz?lesson={lessons[2]['id']}" in res.value.text and "1 new question" in res.value.text
    weakest = await ex.execute("study_quiz_me", {"name": "docker"}, ctx=Ctx(actor="user", user_text="x"))
    assert f"lesson={lessons[1]['id']}" in weakest.value.text                       # no lesson named: the weakest one
    nothing = await ex.execute("study_quiz_me", {"name": "knitting"}, ctx=Ctx(actor="user", user_text="x"))
    assert "No study course" in nothing.value.text
    opened = await ex.execute("study_open", {"name": "docker"}, ctx=Ctx(actor="user", user_text="x"))
    assert "Worth another look: Bridge networks" in opened.value.text
