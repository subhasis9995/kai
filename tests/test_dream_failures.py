"""PD-24 / DB-L3: dream replays failed runs and `down` runs into reviewable procedural lessons."""
import json

from kai.dream import DreamEngine
from kai.feedback import FeedbackStore
from kai.memory_cortex import MemoryCortex
from kai.runs import RunStore
from kai.store import Store


def mk(tmp_path, reply=None):
    st = Store(tmp_path / "d.db")
    calls = []

    async def ask(kind, prompt):
        calls.append((kind, prompt))
        return reply or json.dumps({"lessons": [{"tool": "browser_goto", "condition": "login pages", "action": "avoid retrying without checking the captcha"}]})

    cx = MemoryCortex(st)
    eng = DreamEngine(store=st, cortex=cx, llm=None, lesson_llm=ask)
    return eng, RunStore(st), FeedbackStore(st), cx, calls


async def test_failed_run_yields_one_lesson_idempotent(tmp_path):
    eng, runs, fb, cx, calls = mk(tmp_path)
    rid = runs.create("browser", "log in to the bank")
    runs.update(rid, status="error", final="blocked by captcha")
    assert await eng.replay_failures() == 1
    assert await eng.replay_failures() == 0 and len(calls) == 1   # idempotent: no second call for the same run
    ls = eng.lessons()
    assert len(ls) == 1 and ls[0]["confidence"] <= 0.7 and "captcha" in ls[0]["object"] and ls[0]["subject"] == "browser_goto"


async def test_down_feedback_run_is_replayed_even_if_done(tmp_path):
    eng, runs, fb, cx, calls = mk(tmp_path)
    ok = runs.create("chat", "plan my trip")
    runs.update(ok, status="done", final="x")
    bad = runs.create("chat", "book flight")
    runs.update(bad, status="done", final="wrong flight")
    fb.add("run", bad, "down", note="wrong date")
    assert await eng.replay_failures() == 1
    assert "wrong date" in calls[0][1] and "book flight" in calls[0][1]


async def test_confidence_capped_and_bad_json_ignored(tmp_path):
    eng, runs, *_ = mk(tmp_path, reply=json.dumps({"lessons": [{"tool": "t", "condition": "c", "action": "a", "confidence": 0.99}]}))
    rid = runs.create("browser", "g")
    runs.update(rid, status="error", final="e")
    await eng.replay_failures()
    assert eng.lessons()[0]["confidence"] == 0.7


async def test_reject_lesson_removes_it(tmp_path):
    eng, runs, *_ = mk(tmp_path)
    rid = runs.create("browser", "g")
    runs.update(rid, status="error", final="e")
    await eng.replay_failures()
    lid = eng.lessons()[0]["id"]
    assert eng.reject_lesson(lid) is True and eng.lessons() == []
    assert await eng.replay_failures() == 0   # rejected lessons are not regenerated


def test_lessons_api_lists_and_rejects(tmp_path):
    import asyncio

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from kai.audit import Audit
    from kai.errors import install_handlers
    from kai.memory import MemoryStore
    from kai.memory_api import make_memory_api
    eng, runs, fb, cx, _ = mk(tmp_path)
    rid = runs.create("browser", "g")
    runs.update(rid, status="error", final="e")
    asyncio.run(eng.replay_failures())
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_memory_api(MemoryStore(eng.st), None, Audit(eng.st), eng.st, brain=object(), dream=eng))
    c = TestClient(app)
    ls = c.get("/api/brain/lessons").json()["lessons"]
    assert len(ls) == 1
    assert c.delete(f"/api/brain/lessons/{ls[0]['id']}").status_code == 200
    assert c.get("/api/brain/lessons").json()["lessons"] == []
    assert c.delete("/api/brain/lessons/999").status_code == 404
