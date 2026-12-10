"""Stock reviews as durable background jobs (PS-17 / S-N7).

`start` validates the name, stores a row and returns at once; one review runs at a time (the model call and the data sites are the slow
parts); progress is stored and published on the event bus; the finished report is kept as JSON, chat markdown and an HTML page.
A restart marks unfinished rows `interrupted` and never re-runs them (it would spend money again unasked). The same stock asked twice while
a review runs returns the same job. `on_finish(row)` (set by the web app) posts the result into the chat that asked; its failures are logged only."""
from __future__ import annotations

import asyncio
import datetime
import inspect
import json
import logging
import uuid

from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .. import aio
from ..errors import AppError, NotFound
from ..store import ensure_column
from .names import clean_symbol
from .report import to_html, to_markdown

log = logging.getLogger("kai.stockreview")
SCHEMA = """
create table if not exists stock_review(
  id text primary key, query text not null, symbol text, name text, status text not null, step text, report text, markdown text,
  html text, error text, session text, created_at text not null, finished_at text, steps text not null default '[]');
create index if not exists stock_review_created on stock_review(created_at);
"""
ACTIVE, TERMINAL = ("queued", "running"), ("done", "failed", "cancelled", "interrupted")
# Where each step puts the bar (the work board shows it as a progress fraction); the five steps mirror `StockResearch.run`.
STEP_PROGRESS = {"Waiting to start": 0.02, "Starting": 0.05, "Finding the company": 0.1, "Reading the financials and prices": 0.3,
                 "Reading the news": 0.55, "Writing the review": 0.75, "Done": 1.0}


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


class StockReviews:
    def __init__(self, store, research, bus=None, audit=None):
        self.st, self.research, self.bus, self.audit = store, research, bus, audit
        self.on_finish = None
        self._sem = asyncio.Semaphore(1)
        self._tasks: dict[str, asyncio.Task] = {}
        store.conn.executescript(SCHEMA)
        ensure_column(store.conn, "stock_review", "steps", "text not null default '[]'")
        with store.conn:
            store.conn.execute("update stock_review set status='interrupted', finished_at=?, error=coalesce(error,'app restarted') where status in ('queued','running')", (_now(),))

    # ---- reading -------------------------------------------------------------------------------------------------
    def _row(self, rid: str) -> dict:
        r = self.st.conn.execute("select * from stock_review where id=?", (rid,)).fetchone()
        if r is None:
            raise NotFound(f"no stock review {rid!r}")
        return dict(r)

    def get(self, rid: str, full: bool = False) -> dict:
        row = self._row(rid)
        out = {k: v for k, v in row.items() if k not in ("report", "markdown", "html")}
        out["steps"] = json.loads(row.get("steps") or "[]")
        if full:
            out["report"] = json.loads(row["report"]) if row["report"] else None
            out["markdown"] = row["markdown"]
        elif row["report"]:
            out["report"] = json.loads(row["report"])
        return out

    def html(self, rid: str) -> str:
        row = self._row(rid)
        if not row["html"]:
            raise NotFound("This review has no report yet.", "It is still running or it failed.")
        return row["html"]

    def list(self, limit: int = 30) -> list[dict]:
        rows = self.st.conn.execute("select id,query,symbol,name,status,step,error,session,created_at,finished_at,steps from stock_review order by created_at desc limit ?",
                                    (limit,)).fetchall()
        return [{**dict(r), "steps": json.loads(r["steps"] or "[]")} for r in rows]

    async def wait(self, rid: str) -> dict:
        t = self._tasks.get(rid)
        if t is not None:
            await asyncio.gather(t, return_exceptions=True)
        return self.get(rid)

    # ---- writing -------------------------------------------------------------------------------------------------
    def _update(self, rid: str, **f):
        cols = ", ".join(f"{k}=?" for k in f)
        with self.st.conn:
            self.st.conn.execute(f"update stock_review set {cols} where id=?", (*f.values(), rid))

    def _log_step(self, rid: str, step: str):
        """Keep the step and when it began, so the card can show 'Reading the news, 21 s in'."""
        row = self.st.conn.execute("select steps from stock_review where id=?", (rid,)).fetchone()
        steps = json.loads((row["steps"] if row else None) or "[]")
        steps.append({"step": step, "at": _now()})
        self._update(rid, step=step, steps=json.dumps(steps))

    def _publish(self, rid: str, **data):
        if self.bus is not None:
            self.bus.publish("stock_review", {"id": rid, **data})

    async def start(self, query: str, session: str | None = None) -> dict:
        q = clean_symbol(query)
        existing = self.st.conn.execute("select id from stock_review where lower(query)=lower(?) and status in ('queued','running') limit 1", (q,)).fetchone()
        if existing:
            return self.get(existing["id"])
        rid = uuid.uuid4().hex[:12]
        with self.st.conn:
            self.st.conn.execute("insert into stock_review(id,query,status,step,session,created_at) values(?,?,?,?,?,?)", (rid, q, "queued", "Waiting to start", session, _now()))
        if self.audit is not None:
            self.audit.record("stocks", "review.start", rid, meta={"query": q})
        self._publish(rid, status="queued", step="Waiting to start")
        self._tasks[rid] = asyncio.get_running_loop().create_task(self._run(rid, q))
        return self.get(rid)

    async def cancel(self, rid: str) -> dict:
        row = self._row(rid)
        if row["status"] not in ACTIVE:
            return self.get(rid)
        t = self._tasks.get(rid)
        if t is not None:
            t.cancel()
            await asyncio.gather(t, return_exceptions=True)
        else:
            self._update(rid, status="cancelled", finished_at=_now())
        return self.get(rid)

    async def _run(self, rid: str, query: str):
        status = "failed"
        try:
            async with self._sem:
                self._update(rid, status="running")
                self._log_step(rid, "Starting")
                self._publish(rid, status="running", step="Starting")

                async def progress(step: str):
                    await aio.run_blocking(self._log_step, rid, step)
                    self._publish(rid, status="running", step=step)

                rep = await self.research.run(query, progress=progress, ref=rid)
            url = f"/api/stocks/reviews/{rid}/report"
            md = await aio.run_blocking(to_markdown, rep, url)
            html = await aio.run_blocking(to_html, rep)
            self._update(rid, status="done", step="Done", symbol=rep["symbol"], name=rep["name"], report=json.dumps(rep), markdown=md, html=html, finished_at=_now())
            status = "done"
        except asyncio.CancelledError:
            self._update(rid, status="cancelled", step="Cancelled", finished_at=_now())
            status = "cancelled"
        except AppError as e:
            self._update(rid, status="failed", step="Failed", error=f"{e.message} {getattr(e, 'hint', '') or ''}".strip()[:300], finished_at=_now())
        except Exception as e:  # noqa: BLE001 - a job failure is a result, never a crash of the runner
            log.warning("stock review %s failed: %s", rid, e, exc_info=True)
            self._update(rid, status="failed", step="Failed", error="Something went wrong while building the review. It was logged.", finished_at=_now())
        self._publish(rid, status=status)
        try:
            if self.on_finish is not None and status != "cancelled":
                try:
                    r = self.on_finish(self.get(rid, full=True))
                    if inspect.isawaitable(r):
                        await r
                except Exception:  # noqa: BLE001 - posting to the chat is a courtesy; the review is already saved
                    log.warning("stock review finish hook failed", exc_info=True)
        finally:
            self._tasks.pop(rid, None)   # only now: `wait()` must also cover the hook


class StartIn(BaseModel):
    query: str = Field(min_length=1, max_length=60)
    session: str = ""


def make_stocks_api(svc: StockReviews) -> APIRouter:
    r = APIRouter(prefix="/api/stocks")

    @r.post("/reviews")
    async def start(body: StartIn):
        return await svc.start(body.query, session=body.session or None)

    @r.get("/reviews")
    async def reviews(limit: int = 30):
        return {"reviews": await aio.run_blocking(svc.list, max(1, min(limit, 100)))}

    @r.get("/reviews/{rid}")
    async def one(rid: str):
        return await aio.run_blocking(svc.get, rid)

    @r.get("/reviews/{rid}/report")
    async def page(rid: str):
        html = await aio.run_blocking(svc.html, rid)
        return HTMLResponse(html, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'",
                                           "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})

    @r.post("/reviews/{rid}/cancel")
    async def cancel(rid: str):
        return await svc.cancel(rid)

    return r
