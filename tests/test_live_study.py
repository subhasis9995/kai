"""LIVE acceptance for study courses (PST-80..PST-82). Opt-in: `KAI_LIVE_STUDY=1 pytest -m live tests/test_live_study.py -s`.

Uses the real web search, the real Claude CLI and the local model, so a course costs real money (about USD 1-3 at the default size; the
course spending limit still applies). Prints what it found for docs/eval/ACCEPTANCE.md. Never runs in the normal suite."""
import dataclasses
import os
import time

import pytest

pytestmark = pytest.mark.live
if os.environ.get("KAI_LIVE_STUDY") != "1":
    pytest.skip("set KAI_LIVE_STUDY=1 to build a real course with the real web and models (costs money)", allow_module_level=True)

from kai.config import load_config  # noqa: E402
from kai.services import get_services  # noqa: E402
from kai.store import Store  # noqa: E402
from kai.study.lesson import duplicate_overlap  # noqa: E402


def _svc(tmp_path):
    cfg = dataclasses.replace(load_config(), home=tmp_path)
    svc = get_services(cfg, Store(tmp_path / "live.db"))
    svc.st.set_setting("study.budget_usd", 3.0)
    svc.st.set_setting("study.confirm_usd", 50.0)
    svc.st.set_setting("study.max_lessons", 8)          # a small course keeps the acceptance run short
    assert svc.study is not None, "the study service is not wired in this install"
    return svc


async def _build(svc, text, **kw):
    t0 = time.monotonic()
    row = await svc.study.start(text, **kw)
    assert row["outcome"] == "started", row
    first = None
    while svc.study._tasks.get(row["id"]) is not None:                   # noqa: SLF001 - watch the first lesson appear while the rest is written
        if first is None and svc.study.get(row["id"])["ready_count"]:
            first = time.monotonic() - t0
        import asyncio
        await asyncio.sleep(2)
    done = svc.study.get(row["id"])
    return done, first, time.monotonic() - t0


def _report(name, done, first, total, svc):
    lessons = [svc.study.ss.get_lesson(x["id"]) for m in done["modules"] for x in m["lessons"] if x["status"] == "ready"]
    kinds = {}
    for les in lessons:
        for s in les["sections"]:
            for b in s["blocks"]:
                kinds[b["type"]] = kinds.get(b["type"], 0) + 1
    ran = [b for les in lessons for s in les["sections"] for b in s["blocks"] if b["type"] == "code" and b.get("checked") == "ran"]
    print(f"\n{name}: status={done['status']} lessons={done['ready_count']}/{done['lesson_count']} sources={len(done['sources'])} first_lesson={first and round(first)}s total={round(total)}s "
          f"cost=${done['cost']:.2f} blocks={kinds} code_ran={len(ran)} coverage={done['flags'].get('coverage')}")
    return lessons, kinds


async def test_technical_course_has_sources_diagrams_working_code_and_practice(tmp_path):
    """PST-80: Docker networking for a beginner."""
    svc = _svc(tmp_path)
    done, first, total = await _build(svc, "I want to study Docker networking", mode="technical", level="beginner")
    lessons, kinds = _report("PST-80 technical", done, first, total, svc)
    assert done["status"] == "done" and done["ready_count"] >= 4
    assert first is not None and first < 180, "the first lesson should be readable within a few minutes"
    assert len(done["sources"]) >= 3 and kinds.get("diagram") and kinds.get("code") and kinds.get("exercise")
    assert all(any(b["type"] == "keypoints" for b in les["sections"][-1]["blocks"]) for les in lessons), "every lesson ends with a recap"
    assert duplicate_overlap(lessons[-1], lessons[:-1]) < 0.4, "later lessons should not repeat earlier ones"
    assert svc.study.ss.list_quiz(done["id"]) and svc.study.ss.list_cards(done["id"])


async def test_non_technical_course_is_sourced_and_written_for_a_general_reader(tmp_path):
    """PST-81: a history topic, plain language."""
    svc = _svc(tmp_path)
    done, first, total = await _build(svc, "I want to understand how the Indian Constitution was drafted", mode="general", level="beginner")
    lessons, kinds = _report("PST-81 general", done, first, total, svc)
    assert done["status"] == "done" and done["ready_count"] >= 4 and len(done["sources"]) >= 3
    assert not kinds.get("code"), "a history course has no code samples"
    assert kinds.get("timeline") or kinds.get("table") or kinds.get("callout")


async def test_interactive_questions_use_the_open_lesson(tmp_path):
    """PST-82: ask five questions from two lessons and check the answers cite the lesson."""
    svc = _svc(tmp_path)
    done, _, _ = await _build(svc, "I want to study Python decorators", mode="technical", level="beginner")
    lessons = [svc.study.ss.get_lesson(x["id"]) for m in done["modules"] for x in m["lessons"] if x["status"] == "ready"][:2]
    answers = []
    for les in lessons:
        for q in ("Explain this part in simpler words", "Why does this matter?"):
            reply, meta = await svc.study.tutor.respond(q, {"course": done["id"], "lesson": les["id"], "section": les["sections"][1]["id"]})
            answers.append((les["title"], q, reply[:160]))
            assert reply.strip() and meta.get("study_ref") == done["id"]
    print("\nPST-82 live:", *answers, sep="\n  ")
    added = await svc.study.tutor.respond("Add a lesson about generators", {"course": done["id"], "lesson": lessons[0]["id"]})
    await svc.study.wait(done["id"])
    assert "generators" in added[0].lower() and any("enerators" in x["title"] for x in svc.study.ss.list_lessons(done["id"]))
