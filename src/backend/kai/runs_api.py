"""Generic durable-runs API (PC-23/C-R5): one read surface across every `kind` of `RunStore`-backed run
(browser today; routine/chat/desktop as they land). Live steps ride the existing event bus per kind
(`RunStore.update` already publishes to a topic named after the run's `kind`, e.g. `bus.publish("browser", ...)`,
`bus.publish("routine", ...)`) - this router only adds the request/response half."""
from fastapi import APIRouter

from .api_util import A
from .runs import RunStore


def make_runs_api(store, bus=None) -> APIRouter:
    r = APIRouter()
    rs = A(RunStore(store, bus=bus))

    @r.get("/api/runs")
    async def runs(kind: str | None = None, status: str | None = None, limit: int = 50):
        rows = await rs.list(kind=kind, limit=min(limit, 200))
        return {"runs": [x for x in rows if status is None or x["status"] == status] if status else rows}

    @r.get("/api/runs/{rid}")
    async def run(rid: str):
        return await rs.get(rid)

    return r
