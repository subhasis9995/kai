"""Event-sourced step log of an agent run (RT-05, PRT-06, PRF-40).

One row per executed loop step, in the main `Store` (table `agent_steps`, schema in `runtime_store.py`). A row is written
once with its final status, in one transaction; only an `awaiting_approval` row is updated later, when its review is
resolved. Every method is async and runs on the blocking pool through `Store.atx`.

Statuses (closed set, `STEP_STATUS`):
- `completed`          the tool ran (`ok`);
- `failed`             the tool errored or its outcome is unknown (`error`, `uncertain`);
- `denied`             the policy or the user refused it;
- `awaiting_approval`  a review card is open (`review_id` set); `AgentRunner.resume` resolves it.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

from . import runtime_store

COMPLETED, FAILED, DENIED, AWAITING = "completed", "failed", "denied", "awaiting_approval"
STEP_STATUS = (COMPLETED, FAILED, DENIED, AWAITING)

_COLS = "id, run_id, step_index, action_json, status, result_json, review_id, created_at, updated_at"


def status_for(exec_status: str) -> str:
    """Map an `ExecResult.status` to a step status."""
    return {"ok": COMPLETED, "review": AWAITING, "denied": DENIED}.get(exec_status, FAILED)


def _row(r) -> dict[str, Any]:
    return {
        "id": r["id"],
        "run_id": r["run_id"],
        "step_index": r["step_index"],
        "action": json.loads(r["action_json"]),
        "status": r["status"],
        "result": json.loads(r["result_json"]) if r["result_json"] else None,
        "review_id": r["review_id"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def _dump(v: Any) -> str | None:
    return json.dumps(v, sort_keys=True, default=str) if v is not None else None


class AgentStepStore:
    def __init__(self, store):
        self.store = store
        runtime_store.ensure_schema(store)

    async def record(self, run_id: str, step_index: int, action: dict[str, Any], status: str, result: Any = None, *,
                     review_id: str | None = None, also: Callable[[Any], Any] | None = None) -> str:
        """Insert one step with its final status (one transaction). `also(conn)` runs in the same transaction (e.g. the
        `agent_run` update for the same step). Raises `sqlite3.IntegrityError` when (run_id, step_index) already exists."""
        if status not in STEP_STATUS:
            raise ValueError(f"unknown step status: {status}")
        step_id = f"step_{uuid.uuid4().hex[:12]}"
        ts = runtime_store.now()

        def tx(conn):
            conn.execute(f"insert into agent_steps({_COLS}) values(?,?,?,?,?,?,?,?,?)",
                         (step_id, run_id, int(step_index), _dump(action) or "{}", status, _dump(result), review_id, ts, ts))
            if also is not None:
                also(conn)
            return step_id
        return await self.store.atx(tx)

    async def finish(self, step_id: str, status: str, result: Any = None, *, also: Callable[[Any], Any] | None = None) -> None:
        """Close an `awaiting_approval` step (its review was resolved). Any other row is left alone: a step is final once
        written, so a second resume can never rewrite it. Raises `ValueError` when the step is not awaiting approval."""
        if status not in STEP_STATUS or status == AWAITING:
            raise ValueError(f"bad final step status: {status}")
        ts = runtime_store.now()

        def tx(conn):
            n = conn.execute("update agent_steps set status=?, result_json=?, updated_at=? where id=? and status=?",
                             (status, _dump(result), ts, step_id, AWAITING)).rowcount
            if n != 1:
                raise ValueError(f"step {step_id} is not awaiting approval")
            if also is not None:
                also(conn)
        await self.store.atx(tx)

    async def latest(self, run_id: str) -> dict[str, Any] | None:
        rows = await self.store.atx(lambda c: c.execute(
            f"select {_COLS} from agent_steps where run_id=? order by step_index desc limit 1", (run_id,)).fetchall())
        return _row(rows[0]) if rows else None

    async def steps(self, run_id: str) -> list[dict[str, Any]]:
        rows = await self.store.atx(lambda c: c.execute(
            f"select {_COLS} from agent_steps where run_id=? order by step_index", (run_id,)).fetchall())
        return [_row(r) for r in rows]

    async def awaiting(self, run_id: str) -> dict[str, Any] | None:
        """The step whose review is still open, if the run is paused on one."""
        rows = await self.store.atx(lambda c: c.execute(
            f"select {_COLS} from agent_steps where run_id=? and status=? order by step_index desc limit 1",
            (run_id, AWAITING)).fetchall())
        return _row(rows[0]) if rows else None

    async def by_review(self, review_id: str) -> dict[str, Any] | None:
        rows = await self.store.atx(lambda c: c.execute(
            f"select {_COLS} from agent_steps where review_id=? limit 1", (review_id,)).fetchall())
        return _row(rows[0]) if rows else None

    async def last_index(self, run_id: str) -> int:
        rows = await self.store.atx(lambda c: c.execute(
            "select coalesce(max(step_index), 0) from agent_steps where run_id=?", (run_id,)).fetchall())
        return int(rows[0][0]) if rows else 0
