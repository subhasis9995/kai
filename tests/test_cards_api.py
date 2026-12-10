import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.cards import CardStore
from kai.cards_api import make_cards_api
from kai.errors import install_handlers
from kai.profile import ProfileStore
from kai.scheduler import Scheduler
from kai.store import Store


def mk(tmp_path, handler=None):
    st = Store(tmp_path / "d.db")
    cards, au = CardStore(st), Audit(st)
    ps = ProfileStore(st)
    sched = Scheduler(st, au, ps)
    ran = []
    sched.register("morning_brief", handler or (lambda day: ran.append(day)), "07:30")
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_cards_api(st, cards, sched, au))
    c = cards.add("2026-09-25", "news", "Story A", "Body A", category="politics", sources=[{"n": 1, "title": "t", "url": "https://u"}])
    cards.add("2026-09-24", "ai", "Paper B", "Body B", category="paper")
    return TestClient(app), cards, st, sched, ran, c


def test_list_days_and_filters(tmp_path):
    c, cards, st, *_ = mk(tmp_path)
    r = c.get("/api/cards?day=2026-09-25").json()
    assert [x["title"] for x in r["cards"]] == ["Story A"] and r["counts"]["unread"] == 1
    assert [d["day"] for d in c.get("/api/cards/days").json()["days"]] == ["2026-09-25", "2026-09-24"]
    assert c.get("/api/cards?q=paper").json()["cards"][0]["title"] == "Paper B"
    assert c.get("/api/cards?kind=ai").json()["cards"][0]["title"] == "Paper B"


def test_read_star_dismiss_endpoints(tmp_path):
    c, cards, st, sched, ran, cid = mk(tmp_path)
    assert c.post(f"/api/cards/{cid}/read", json={"value": True}).json()["read"] == 1
    assert c.post(f"/api/cards/{cid}/star", json={"value": True}).json()["starred"] == 1
    assert c.get("/api/cards?starred=true").json()["cards"][0]["id"] == cid
    c.post(f"/api/cards/{cid}/dismiss", json={"value": True})
    assert c.get("/api/cards?day=2026-09-25").json()["cards"] == []
    r = c.post("/api/cards/999/star", json={"value": True})
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_discuss_seeds_chat_session_with_card(tmp_path):
    c, cards, st, sched, ran, cid = mk(tmp_path)
    sid = c.post(f"/api/cards/{cid}/discuss").json()["session_id"]
    msgs = st.get_chat(sid)
    assert msgs and "Story A" in msgs[0]["content"] and "Body A" in msgs[0]["content"] and msgs[0]["role"] == "assistant"
    assert st.get_session(sid)["title"].startswith("Story A")
    assert c.post(f"/api/cards/{cid}/discuss").json()["session_id"] == sid  # idempotent per card


def test_jobs_list_and_manual_run_in_background(tmp_path):
    c, cards, st, sched, ran, _ = mk(tmp_path)
    with c:
        jobs = c.get("/api/jobs").json()["jobs"]
        assert jobs[0]["name"] == "morning_brief" and jobs[0]["at"] == "07:30"
        assert c.post("/api/jobs/morning_brief/run").status_code == 202
        for _ in range(50):
            if ran:
                break
            time.sleep(0.05)
        assert len(ran) == 1
        assert c.post("/api/jobs/nope/run").status_code == 404
        assert c.post("/api/jobs/morning_brief/enable", json={"value": False}).json()["enabled"] is False


def test_double_refresh_rejected_while_running(tmp_path):
    import threading
    gate = threading.Event()
    c, cards, st, sched, ran, _ = mk(tmp_path, handler=lambda day: gate.wait(2))
    with c:  # one long-lived loop for the whole block, like the real server (the job is a background task on it)
        assert c.post("/api/jobs/morning_brief/run").status_code == 202
        time.sleep(0.1)
        r = c.post("/api/jobs/morning_brief/run")
        assert r.status_code == 409 and r.json()["error"]["code"] == "CONFLICT"
        gate.set()
        for _ in range(100):
            if not sched.running:
                break
            time.sleep(0.02)
        assert not sched.running


async def test_run_job_is_a_supervised_task_and_reaped_on_stop(tmp_path):
    import asyncio

    import httpx
    started = asyncio.Event()

    async def hang(day):
        started.set()
        await asyncio.sleep(3600)
    c, cards, st, sched, ran, _ = mk(tmp_path, handler=hang)
    app = c.app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as ac:
        assert (await ac.post("/api/jobs/morning_brief/run")).status_code == 202
        await asyncio.wait_for(started.wait(), 2)
        assert sched.sup.running == ["job-morning_brief"]
        assert (await ac.post("/api/jobs/morning_brief/run")).status_code == 409
        await sched.stop()
        assert sched.sup.running == [] and not sched.running
        assert (await ac.get("/api/jobs")).json()["jobs"][0]["running"] is False
