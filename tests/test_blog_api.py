"""PBW-15 / BW-6: the blog HTTP API - start, list, read, markdown download, cancel, resume - with a scripted model."""
import httpx
import pytest
from fastapi import FastAPI
from tests.test_blog_service import FakeGateway

from kai.blog.api import make_blog_api
from kai.blog.service import BlogWriterService
from kai.errors import install_handlers
from kai.store import Store


@pytest.fixture
async def api(tmp_path):
    svc = BlogWriterService(Store(tmp_path / "b.db"), llm=FakeGateway(), workspace_root=tmp_path / "w")
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_blog_api(svc))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c, svc


async def test_start_list_read_and_download(api):
    c, svc = api
    r = await c.post("/api/blog", json={"topic": "Raft consensus", "session": "s1"})
    assert r.status_code == 200
    bid = r.json()["id"]
    await svc.wait_post(bid)
    posts = (await c.get("/api/blog")).json()["posts"]
    assert [p["id"] for p in posts] == [bid] and "final_markdown" not in posts[0]       # the list stays light
    full = (await c.get(f"/api/blog/{bid}")).json()
    assert full["status"] == "ready" and full["final_markdown"].startswith("# ") and full["stage_done"][-1] == "editing"
    md = await c.get(f"/api/blog/{bid}/markdown")
    assert md.status_code == 200 and md.text.startswith("# ") and "attachment" in md.headers["content-disposition"]


async def test_unknown_post_is_404_and_empty_topic_is_rejected(api):
    c, _ = api
    assert (await c.get("/api/blog/blog_nope")).status_code == 404
    assert (await c.post("/api/blog", json={"topic": "  "})).status_code in (400, 422)


async def test_cancel_and_resume_flow(api):
    c, svc = api
    bid = svc.store.create_post(topic="Raft", slug="raft", session="s1")
    svc.store.move(bid, "researching")
    assert (await c.post(f"/api/blog/{bid}/resume")).status_code == 409          # only a stopped post can resume
    r = await c.post(f"/api/blog/{bid}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert (await c.get(f"/api/blog/{bid}/markdown")).status_code == 409         # nothing written yet
    svc.store.reopen(bid)
    svc.store.move(bid, "failed", error="boom")
    r = await c.post(f"/api/blog/{bid}/resume")
    assert r.status_code == 200
    await svc.wait_post(bid)
    assert svc.store.get_post(bid)["status"] == "ready"


async def test_revise_endpoint(api):
    c, svc = api
    bid = (await c.post("/api/blog", json={"topic": "Raft consensus"})).json()["id"]
    await svc.wait_post(bid)
    r = await c.post(f"/api/blog/{bid}/revise", json={"instruction": "make it shorter"})
    assert r.status_code == 200 and r.json()["status"] == "editing"
    await svc.wait_post(bid)
    assert svc.store.get_post(bid)["flags"]["revisions"] == ["make it shorter"]
    other = svc.store.create_post(topic="x", slug="x")
    assert (await c.post(f"/api/blog/{other}/revise", json={"instruction": "shorter"})).status_code == 409      # not finished
