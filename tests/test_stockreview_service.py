"""PS-17 / S-N7: reviews as durable background jobs - start, progress, finish, restart safety, one at a time per stock, HTTP API."""
import asyncio

import httpx
import pytest
from fastapi import FastAPI
from tests.test_stockreview_research import GOOD, make  # noqa: F401

from kai.errors import ProviderDown, Validation, install_handlers
from kai.stockreview.service import StockReviews, make_stocks_api
from kai.store import Store


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, t, d):
        self.events.append((t, d))


def service(tmp_path, research=None, **kw):
    st = Store(tmp_path / "s.db")
    r, _ = make()
    return StockReviews(st, research or r, bus=Bus(), **kw), st


async def test_start_returns_at_once_and_the_review_finishes_with_report_markdown_and_html(tmp_path):
    svc, st = service(tmp_path)
    row = await svc.start("hdfc bank", session="s1")
    assert row["status"] in ("queued", "running") and row["id"]
    done = await svc.wait(row["id"])
    assert done["status"] == "done" and done["name"] == "HDFC Bank Ltd" and done["symbol"] == "HDFCBANK"
    full = svc.get(row["id"], full=True)
    assert full["report"]["verdict"] and "## HDFC Bank Ltd" in full["markdown"] and f"/api/stocks/reviews/{row['id']}/report" in full["markdown"]
    assert "<html" in svc.html(row["id"])
    assert [e[1]["status"] for e in svc.bus.events if e[0] == "stock_review"][-1] == "done"


async def test_progress_steps_are_stored_and_published(tmp_path):
    svc, _ = service(tmp_path)
    row = await svc.start("hdfc bank")
    await svc.wait(row["id"])
    steps = [e[1]["step"] for e in svc.bus.events if e[0] == "stock_review" and e[1].get("step")]
    assert "Reading the news" in steps and "Writing the review" in steps


async def test_a_failed_review_is_a_plain_error_row_and_the_hook_still_runs(tmp_path):
    r, _ = make()

    async def boom(sym):
        raise ProviderDown("Could not load the financials.", "Try again later.")
    r.fetch_company = boom
    seen = []
    svc, _ = service(tmp_path, research=r)
    svc.on_finish = lambda row: seen.append(row["status"])
    row = await svc.start("hdfc bank")
    done = await svc.wait(row["id"])
    assert done["status"] == "failed" and "financials" in done["error"] and seen == ["failed"]


async def test_on_finish_is_called_with_the_finished_row_and_its_errors_are_swallowed(tmp_path):
    svc, _ = service(tmp_path)
    got = []

    async def hook(row):
        got.append(row["status"])
        raise RuntimeError("chat is down")
    svc.on_finish = hook
    row = await svc.start("hdfc bank")
    assert (await svc.wait(row["id"]))["status"] == "done" and got == ["done"]


async def test_a_second_start_for_the_same_stock_while_running_returns_the_same_job(tmp_path):
    gate = asyncio.Event()
    r, _ = make()
    orig = r.fetch_company

    async def slow(sym):
        await gate.wait()
        return await orig(sym)
    r.fetch_company = slow
    svc, _ = service(tmp_path, research=r)
    a = await svc.start("HDFC Bank")
    b = await svc.start("hdfc bank")
    assert a["id"] == b["id"] and len(svc.list()) == 1
    gate.set()
    await svc.wait(a["id"])


async def test_bad_names_are_refused_before_anything_starts(tmp_path):
    svc, _ = service(tmp_path)
    with pytest.raises(Validation):
        await svc.start("a;rm -rf /")
    assert svc.list() == []


async def test_cancel_stops_a_running_review(tmp_path):
    gate = asyncio.Event()
    r, _ = make()

    async def slow(sym):
        await gate.wait()
    r.fetch_company = slow
    svc, _ = service(tmp_path, research=r)
    row = await svc.start("hdfc bank")
    await asyncio.sleep(0.05)
    out = await svc.cancel(row["id"])
    assert out["status"] == "cancelled"


async def test_a_restart_marks_unfinished_reviews_interrupted_and_never_reruns_them(tmp_path):
    svc, st = service(tmp_path)
    with st.conn:
        st.conn.execute("insert into stock_review(id,query,status,created_at) values('old','x','running','2026-10-07T00:00:00+00:00')")
    again = StockReviews(st, svc.research)
    assert again.get("old")["status"] == "interrupted"


async def test_api_start_list_get_and_report_page(tmp_path):
    svc, st = service(tmp_path)
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_stocks_api(svc))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/api/stocks/reviews", json={"query": "hdfc bank"})
        assert r.status_code == 200
        rid = r.json()["id"]
        await svc.wait(rid)
        assert (await c.get("/api/stocks/reviews")).json()["reviews"][0]["id"] == rid
        one = (await c.get(f"/api/stocks/reviews/{rid}")).json()
        assert one["status"] == "done" and one["report"]["verdict"] and "html" not in one
        page = await c.get(f"/api/stocks/reviews/{rid}/report")
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html") and "default-src 'none'" in page.headers["content-security-policy"]
        assert (await c.post("/api/stocks/reviews", json={"query": "a;b"})).status_code in (400, 422)
        assert (await c.get("/api/stocks/reviews/nope")).status_code == 404
