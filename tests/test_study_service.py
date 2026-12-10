"""PST-15..PST-19 / ST-3: the course job end to end with fakes - ordering, priority, failure isolation, restart/resume, budget, confirmation, events."""
import asyncio
import re

import pytest
from tests._study_fakes import CURRICULUM, SCOPE_OK, FakeGateway, FakeWeb, lesson_json

from kai.errors import Conflict
from kai.store import Store
from kai.study import settings
from kai.study.service import StudyCourses

NOTES = {"notes": [
    {"s": 1, "text": "A bridge network joins containers on one host so they can reach each other by name.", "kind": "definition"},
    {"s": 2, "text": "Publishing a port maps a host port to a container port so outside clients can connect.", "kind": "fact"},
    {"s": 1, "text": "Bridge networks use virtual ethernet pairs between each container and the bridge.", "kind": "fact"},
]}


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, t, d):
        self.events.append((t, d))

    def of(self, t):
        return [d for k, d in self.events if t == k]


def script(**over):
    return {"study_scope": SCOPE_OK, "study_research": NOTES, "study_curriculum": CURRICULUM, "study_lesson": lesson_json(cite=1), **over}


def make(tmp_path, gw=None, store=None, **kw):
    st = store or Store(tmp_path / "s.db")
    gw = gw or FakeGateway(script())
    web = FakeWeb()
    svc = StudyCourses(st, gw, web.search, web.fetch, bus=Bus(), **kw)
    return svc, st, gw


def lesson_titles(gw):
    return [re.search(r'Lesson \d+: "(.*?)"', c["prompt"]).group(1) for c in gw.calls if c["kind"] == "study_lesson"]


async def test_course_runs_end_to_end_and_publishes_each_lesson_once(tmp_path):
    svc, st, gw = make(tmp_path)
    seen = []
    svc.on_finish = lambda row: seen.append(row["status"])
    row = await svc.start("I want to study Docker networking", session="s1")
    assert row["outcome"] == "started" and row["status"] in ("scoping", "researching")
    done = await svc.wait(row["id"])
    assert done["status"] == "done" and done["ready_count"] == 3 and done["progress"] == 1.0 and done["partial"] == 0
    assert [m["title"] for m in done["modules"]] == ["Basics", "In practice"] and seen == ["done"]
    assert all(c["feature"] == "study" for c in gw.calls) and all(c["ref"] == row["id"] for c in gw.calls if c["kind"] != "study_scope")
    assert len(svc.bus.of("study_lesson_ready")) == 3 and len(svc.bus.of("study_course_done")) == 1
    assert done["sources"] and done["cost"] > 0
    steps = [e["step"] for e in svc.bus.of("study_course_progress")]
    assert "Searching the web" in steps and "Planning the course" in steps and any(s.startswith("Writing lesson") for s in steps)


async def test_opened_lesson_jumps_queue(tmp_path):
    settings_set = None
    svc, st, gw = make(tmp_path)
    st.set_setting("study.concurrency", 1)
    third = {}

    def lessons(prompt, tier):
        if not third:
            cid = svc.ss.list_courses()[0]["id"]
            third["id"] = svc.ss.list_lessons(cid)[2]["id"]
            svc.prioritize(cid, third["id"])
        return lesson_json()
    gw.script["study_lesson"] = lessons
    row = await svc.start("I want to study Docker networking")
    await svc.wait(row["id"])
    assert lesson_titles(gw) == ["What is a container network", "Publishing ports", "Bridge networks"] and settings_set is None


async def test_one_failed_lesson_does_not_stop_the_rest(tmp_path):
    svc, _, gw = make(tmp_path)
    gw.script["study_lesson"] = lambda prompt, tier: "garbage" if '"Bridge networks"' in prompt else lesson_json()
    done = await svc.wait((await svc.start("I want to study Docker networking"))["id"])
    assert done["status"] == "done" and done["ready_count"] == 2
    failed = [x for m in done["modules"] for x in m["lessons"] if x["status"] == "failed"]
    assert [x["title"] for x in failed] == ["Bridge networks"] and failed[0]["error"]


async def test_retry_lesson_writes_it_and_priority_endpoint_is_safe(tmp_path):
    svc, _, gw = make(tmp_path)
    gw.script["study_lesson"] = lambda prompt, tier: "garbage" if '"Bridge networks"' in prompt else lesson_json()
    cid = (await svc.start("I want to study Docker networking"))["id"]
    await svc.wait(cid)
    bad = next(x for x in svc.ss.list_lessons(cid) if x["status"] == "failed")
    gw.script["study_lesson"] = lesson_json()
    await svc.retry_lesson(cid, bad["id"])
    await svc.wait(cid)
    assert svc.ss.get_lesson(bad["id"])["status"] == "ready" and svc.get(cid)["status"] == "done"
    with pytest.raises(Conflict):
        await svc.retry_lesson(cid, bad["id"])
    svc.prioritize(cid, bad["id"])                  # already written: ignored


async def test_restart_marks_interrupted_and_resume_skips_done_lessons(tmp_path):
    svc, st, gw = make(tmp_path)
    cid = (await svc.start("I want to study Docker networking"))["id"]
    await svc.wait(cid)
    les = svc.ss.list_lessons(cid)
    svc.ss.set_lesson(les[2]["id"], status="todo", sections=[])
    svc.ss.conn.execute("update study_course set status='writing' where id=?", (cid,))
    gw2 = FakeGateway(script())
    svc2, _, _ = make(tmp_path, gw=gw2, store=st)                       # app restart
    assert svc2.get(cid)["status"] == "interrupted"
    await svc2.resume(cid)
    done = await svc2.wait(cid)
    assert done["status"] == "done" and done["ready_count"] == 3
    assert gw2.kinds().count("study_lesson") == 1 and "study_research" not in gw2.kinds() and "study_curriculum" not in gw2.kinds()
    with pytest.raises(Conflict):
        await svc2.resume(cid)


async def test_same_topic_twice_is_one_running_course(tmp_path):
    svc, _, gw = make(tmp_path)
    gate = asyncio.Event()

    async def slow(prompt, tier):
        await gate.wait()
        return NOTES
    gw.script["study_research"] = slow
    a = await svc.start("I want to study Docker networking")
    await asyncio.sleep(0)
    b = await svc.start("teach me docker networking")
    assert b["outcome"] == "existing" and b["id"] == a["id"] and len(svc.ss.list_courses()) == 1
    gate.set()
    await svc.wait(a["id"])


async def test_cap_stops_cleanly_with_partial_course(tmp_path):
    svc, st, gw = make(tmp_path)
    st.set_setting("study.budget_usd", 0.03)             # research + plan + 1 lesson at the fake's token prices exceeds it
    st.set_setting("study.concurrency", 1)
    done = await svc.wait((await svc.start("I want to study Docker networking"))["id"])
    assert done["status"] == "done" and done["partial"] == 1 and 1 <= done["ready_count"] < 3 and "spending limit" in done["step"]
    done2 = await svc.get(done["id"]) if False else svc.get(done["id"])
    assert done2["cost"] >= 0.03


async def test_cap_before_any_lesson_fails_with_a_plain_reason(tmp_path):
    svc, st, _ = make(tmp_path)
    st.set_setting("study.budget_usd", 0.001)
    done = await svc.wait((await svc.start("I want to study Docker networking"))["id"])
    assert done["status"] == "failed" and "spending limit" in done["error"]


async def test_expensive_course_asks_to_confirm_then_starts_or_cancels(tmp_path):
    svc, st, gw = make(tmp_path)
    st.set_setting("study.confirm_usd", 0.5)
    row = await svc.start("I want to study Docker networking", session="s1")
    assert row["outcome"] == "confirm" and row["status"] == "waiting" and row["estimate"] > 0.5
    assert gw.kinds() == ["study_scope"] and svc.waiting_for("s1")["id"] == row["id"] and svc.waiting_for("other") is None
    again = await svc.answer(row["id"], "maybe later?")
    assert again["outcome"] == "confirm"
    started = await svc.answer(row["id"], "yes")
    assert started["outcome"] == "started"
    assert (await svc.wait(row["id"]))["status"] == "done"
    row2 = await svc.start("I want to study Rust ownership")
    no = await svc.answer(row2["id"], "no")
    assert no["outcome"] == "cancelled" and svc.get(row2["id"])["status"] == "cancelled"
    forced = await svc.start("I want to study Go channels", confirm=True)
    assert forced["outcome"] == "started"
    await svc.wait(forced["id"])


async def test_unclear_scope_asks_and_a_choice_resumes_the_course(tmp_path):
    gw = FakeGateway(script(study_scope={"subject": "Stoicism", "mode": "", "level": "", "quick": False}))
    svc, _, _ = make(tmp_path, gw=gw)
    row = await svc.start("I want to study Stoicism", session="s9")
    assert row["outcome"] == "asking" and row["questions"][0]["id"] == "style" and svc.waiting_for("s9")["id"] == row["id"]
    got = await svc.answer(row["id"], "Plain-language overview")
    assert got["outcome"] == "started"
    done = await svc.wait(row["id"])
    assert done["mode"] == "general" and done["level"] == "beginner" and done["status"] == "done"


async def test_missing_subject_is_asked_then_taken_from_the_reply(tmp_path):
    gw = FakeGateway(script(study_scope=[{"subject": "", "mode": "", "level": "", "quick": False}, SCOPE_OK]))
    svc, _, _ = make(tmp_path, gw=gw)
    row = await svc.start("I want to study", session="s2")
    assert row["outcome"] == "asking" and row["questions"][0]["id"] == "subject"
    got = await svc.answer(row["id"], "Docker networking")
    assert got["outcome"] == "started" and svc.get(row["id"])["subject"] == "Docker networking"
    await svc.wait(row["id"])


async def test_quick_question_is_declined_without_creating_a_course(tmp_path):
    gw = FakeGateway(script(study_scope={"subject": "capital of France", "quick": True}))
    svc, _, _ = make(tmp_path, gw=gw)
    row = await svc.start("what is the capital of France")
    assert row["outcome"] == "declined" and svc.ss.list_courses() == []


async def test_cancel_mid_run_resets_lessons_and_marks_cancelled(tmp_path):
    svc, _, gw = make(tmp_path)
    started = asyncio.Event()

    async def block(prompt, tier):
        started.set()
        await asyncio.sleep(30)
    gw.script["study_lesson"] = block
    cid = (await svc.start("I want to study Docker networking"))["id"]
    await asyncio.wait_for(started.wait(), 5)
    out = await svc.cancel(cid)
    assert out["status"] == "cancelled"
    assert all(x["status"] != "writing" for x in svc.ss.list_lessons(cid))
    assert (await svc.cancel(cid))["status"] == "cancelled"        # cancelling a stopped course is a no-op


async def test_model_failure_in_planning_is_a_plain_failed_course(tmp_path):
    gw = FakeGateway(script(study_curriculum="nonsense"))
    svc, _, _ = make(tmp_path, gw=gw)
    done = await svc.wait((await svc.start("I want to study Docker networking"))["id"])
    assert done["status"] == "failed" and "plan this course" in done["error"]


async def test_disabled_feature_refuses_to_start(tmp_path):
    svc, st, _ = make(tmp_path)
    st.set_setting("study.enabled", False)
    with pytest.raises(Conflict):
        await svc.start("I want to study Docker networking")
    assert settings.get(st, "study.enabled") is False


async def test_module_statuses_follow_their_lessons_and_waiting_questions_are_kept(tmp_path):
    svc, _, gw = make(tmp_path)
    gw.script["study_lesson"] = lambda prompt, tier: "garbage" if '"Publishing ports"' in prompt else lesson_json()
    done = await svc.wait((await svc.start("I want to study Docker networking"))["id"])
    assert [m["status"] for m in done["modules"]] == ["ready", "failed"]
    gw2 = FakeGateway(script(study_scope={"subject": "Stoicism", "mode": "", "level": "", "quick": False}))
    svc2, _, _ = make(tmp_path / "b", gw=gw2)
    row = await svc2.start("I want to study Stoicism")
    assert svc2.get(row["id"])["flags"]["questions"][0]["id"] == "style"
    await svc2.answer(row["id"], "Plain-language overview")
    assert "questions" not in svc2.get(row["id"])["flags"]
    await svc2.wait(row["id"])


async def test_a_sensitive_subject_marks_the_course_and_the_export_carries_the_notice(tmp_path):
    from kai.study.export import to_markdown
    gw = FakeGateway(script(study_scope={"subject": "Managing type 2 diabetes", "mode": "general", "level": "beginner", "quick": False}))
    svc, _, _ = make(tmp_path, gw=gw)
    done = await svc.wait((await svc.start("I want to study managing type 2 diabetes"))["id"])
    assert done["flags"]["care"] == "medical"
    md = to_markdown(svc.ss.get_course(done["id"]), svc.ss.list_modules(done["id"]), svc.ss.list_lessons(done["id"]), [])
    assert "not medical advice" in md
    plain, _, _ = make(tmp_path / "b")
    other = await plain.wait((await plain.start("I want to study Docker networking"))["id"])
    assert "care" not in other["flags"]


async def test_archiving_hides_a_finished_course_flag_only_and_refuses_an_active_one(tmp_path):
    svc, _, gw = make(tmp_path)
    gate = asyncio.Event()

    async def slow(prompt, tier):
        await gate.wait()
        return NOTES
    gw.script["study_research"] = slow
    cid = (await svc.start("I want to study Docker networking"))["id"]
    await asyncio.sleep(0)
    with pytest.raises(Conflict):
        svc.archive(cid)
    gate.set()
    await svc.wait(cid)
    assert svc.archive(cid)["flags"]["archived"] is True and svc.get(cid)["status"] == "done"
    assert "archived" not in svc.archive(cid, False)["flags"]


async def test_a_named_product_is_pinned_before_research_and_carried_into_every_lesson(tmp_path):
    """PR-04/PR-05: the entity is resolved once, steers the searches, and every lesson prompt carries the focus line."""
    ent = {"canonical": "Docker Engine networking", "vendor": "Docker Inc.", "kind": "technology", "domains": ["docs.docker.com"],
           "aliases": ["docker network"], "related": [], "gist": "Container networking in Docker Engine."}
    svc, st, gw = make(tmp_path, gw=FakeGateway(script(study_entity=ent)))
    web = FakeWeb()
    svc.research.search, svc.research.fetch = web.search, web.fetch
    done = await svc.wait((await svc.start("create a study on docker networking", session="s1"))["id"])
    assert done["status"] == "done" and done["flags"]["entity"]["canonical"] == "Docker Engine networking"
    assert gw.kinds().count("study_entity") == 1
    assert web.searches and web.searches[0][0] == "site:docs.docker.com Docker Engine networking"
    lessons = [c["prompt"] for c in gw.calls if c["kind"] == "study_lesson"]
    assert lessons and all('exactly "Docker Engine networking"' in p for p in lessons)
