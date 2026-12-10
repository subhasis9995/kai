"""PX-11 / X-D5: `/api/delegate/jobs` list/get/cancel, `delegate_output` events, transcript cap."""
import asyncio

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.test_delegate import FakeBus, FakeRun, env, ev, make, ok_stream  # noqa: F401

from kai.delegate import TRANSCRIPT_CAP, make_delegate_api
from kai.errors import install_handlers


def client(d):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_delegate_api(d))
    return TestClient(app)


async def test_list_omits_transcript_and_get_returns_it(env):  # noqa: F811
    d = make(env)
    job = await d.submit("p", str(env[1]))
    await d.wait(job["id"])
    c = client(d)
    rows = c.get("/api/delegate/jobs").json()["jobs"]
    assert [r["id"] for r in rows] == [job["id"]] and "transcript" not in rows[0]
    one = c.get(f"/api/delegate/jobs/{job['id']}").json()
    assert one["status"] == "done" and "work" in one["transcript"] and one["result"] == "all done"


def test_unknown_job_is_404(env):  # noqa: F811
    assert client(make(env)).get("/api/delegate/jobs/nope").status_code == 404


async def test_cancel_endpoint_cancels_a_running_job_and_409_when_finished(env):  # noqa: F811
    gate = asyncio.Event()
    d = make(env, run=FakeRun(gate=gate))
    job = await d.submit("p", str(env[1]))
    await asyncio.sleep(0)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_delegate_api(d))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:  # same loop as the job
        r = await c.post(f"/api/delegate/jobs/{job['id']}/cancel")
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert (await c.post(f"/api/delegate/jobs/{job['id']}/cancel")).status_code == 409


async def test_output_events_and_transcript_cap(env):  # noqa: F811
    big = "x" * (TRANSCRIPT_CAP + 5000)
    lines = [ev(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": big}}),
             *ok_stream()[2:]]
    d = make(env, run=FakeRun(lines=lines))
    job = await d.submit("p", str(env[1]))
    await d.wait(job["id"])
    assert any(t == "delegate_output" and p["job_id"] == job["id"] for t, p in env[2].events)
    got = client(d).get(f"/api/delegate/jobs/{job['id']}").json()
    assert len(got["transcript"]) <= TRANSCRIPT_CAP


def test_settings_roundtrip_validates_and_reports_capability(env, monkeypatch):  # noqa: F811
    d = make(env)
    monkeypatch.setattr(type(d), "probe", lambda self: False)
    c = client(d)
    s = c.get("/api/delegate/settings").json()
    assert s["default_mode"] == "plan" and s["max_concurrent"] == 2 and s["available"] is False
    put = c.put("/api/delegate/settings", json={"roots": [str(env[1])], "default_mode": "edit", "budget_usd": 2,
                                                  "max_budget_usd": 4, "monthly_usd": 20, "max_concurrent": 3})
    assert put.status_code == 200
    got = c.get("/api/delegate/settings").json()
    assert got["roots"] == [str(env[1])] and got["default_mode"] == "edit" and got["max_concurrent"] == 3
    assert d.default_mode() == "edit"
    assert c.put("/api/delegate/settings", json={"default_mode": "root"}).status_code == 422
    assert c.put("/api/delegate/settings", json={"max_concurrent": 99}).status_code == 422
    assert c.put("/api/delegate/settings", json={"budget_usd": 9, "max_budget_usd": 4}).status_code == 400


def test_router_settings_roundtrip(env):  # noqa: F811
    c = client(make(env))
    s = c.get("/api/delegate/settings").json()
    assert s["router"] is True and s["auto_code"] is False
    c.put("/api/delegate/settings", json={"router": False, "auto_research": True})
    got = c.get("/api/delegate/settings").json()
    assert got["router"] is False and got["auto_research"] is True and got["auto_code"] is False
    assert env[0].get_setting("delegate.auto.research") is True and env[0].get_setting("delegate.router") is False
