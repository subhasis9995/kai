"""Fork-join completion barrier (RT-07, PRT-10, PRF-42).

One row per barrier in the main `Store` (table `orchestrator_barrier`, schema in `runtime_store.py`). A barrier knows
its subtask ids; it is ready once every subtask has reported (or it was cancelled).

- `task_completed` is idempotent per subtask: a second report for the same subtask changes nothing and publishes
  nothing (`duplicate: True` in the payload). An id the barrier does not know raises `ValueError`.
- An empty barrier is `completed` the moment it is created.
- The read-modify-write runs in one `Store.atx` transaction (the store's connection lock is held for the whole
  transaction), so concurrent reports never lose a count. The `barrier_progress` event is published after the
  transaction, never while the lock is held.

Statuses: `pending`, then one of `completed`, `completed_partial`, `failed`, `cancelled` (`TERMINAL`).
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from . import runtime_store

PENDING, COMPLETED, PARTIAL, FAILED, CANCELLED = "pending", "completed", "completed_partial", "failed", "cancelled"
TERMINAL = (COMPLETED, PARTIAL, FAILED, CANCELLED)
EVENT = "barrier_progress"


def _payload(r, results: dict[str, Any], status: str, pending: int) -> dict[str, Any]:
    return {"barrier_id": r["barrier_id"], "parent_run_id": r["parent_run_id"], "subtasks": json.loads(r["subtasks_json"]),
            "total_tasks": r["total_tasks"], "pending_tasks": pending, "status": status, "results": results}


def _final_status(results: dict[str, Any]) -> str:
    oks = [bool(v.get("success")) for v in results.values()]
    if all(oks):
        return COMPLETED
    return FAILED if not any(oks) else PARTIAL


class BarrierManager:
    def __init__(self, store, event_bus: Any | None = None):
        self.store = store
        self.event_bus = event_bus
        runtime_store.ensure_schema(store)

    def _publish(self, payload: dict[str, Any]) -> None:
        if self.event_bus is not None and hasattr(self.event_bus, "publish"):
            self.event_bus.publish(EVENT, payload)

    async def create(self, parent_run_id: str, subtask_ids: list[str]) -> str:
        ids = [str(s) for s in subtask_ids]
        if len(set(ids)) != len(ids):
            raise ValueError("subtask ids must be unique")
        barrier_id = f"bar_{uuid.uuid4().hex[:12]}"
        ts = runtime_store.now()
        status = PENDING if ids else COMPLETED

        def tx(conn):
            conn.execute("insert into orchestrator_barrier(barrier_id, parent_run_id, subtasks_json, total_tasks, pending_tasks,"
                         " status, results_json, created_at, updated_at) values(?,?,?,?,?,?,'{}',?,?)",
                         (barrier_id, parent_run_id, json.dumps(ids), len(ids), len(ids), status, ts, ts))
        await self.store.atx(tx)
        if not ids:
            self._publish({"barrier_id": barrier_id, "parent_run_id": parent_run_id, "subtasks": [], "total_tasks": 0,
                           "pending_tasks": 0, "status": COMPLETED, "results": {}})
        return barrier_id

    async def task_completed(self, barrier_id: str, subtask_id: str, success: bool, result: Any = None) -> dict[str, Any]:
        ts = runtime_store.now()

        def tx(conn):
            r = conn.execute("select * from orchestrator_barrier where barrier_id=?", (barrier_id,)).fetchone()
            if not r:
                raise ValueError(f"barrier not found: {barrier_id}")
            if subtask_id not in json.loads(r["subtasks_json"]):
                raise ValueError(f"subtask {subtask_id!r} is not part of barrier {barrier_id}")
            results = json.loads(r["results_json"])
            if subtask_id in results or r["status"] in TERMINAL:   # a repeat, or a report after cancel: no change
                return {**_payload(r, results, r["status"], r["pending_tasks"]), "duplicate": True}
            results[subtask_id] = {"success": bool(success), "result": result}
            pending = r["total_tasks"] - len(results)
            status = PENDING if pending > 0 else _final_status(results)
            conn.execute("update orchestrator_barrier set pending_tasks=?, status=?, results_json=?, updated_at=? "
                         "where barrier_id=?", (pending, status, json.dumps(results, sort_keys=True, default=str), ts, barrier_id))
            return {**_payload(r, results, status, pending), "last_completed_subtask": subtask_id,
                    "last_completed_success": bool(success), "duplicate": False}
        payload = await self.store.atx(tx)
        if not payload["duplicate"]:
            self._publish(payload)
        return payload

    async def cancel(self, barrier_id: str, reason: str = "cancelled") -> dict[str, Any] | None:
        """Mark a still-pending barrier cancelled (the parent run was stopped). A finished barrier is left as it is."""
        ts = runtime_store.now()

        def tx(conn):
            r = conn.execute("select * from orchestrator_barrier where barrier_id=?", (barrier_id,)).fetchone()
            if not r:
                return None
            results = json.loads(r["results_json"])
            if r["status"] in TERMINAL:
                return {**_payload(r, results, r["status"], r["pending_tasks"]), "duplicate": True}
            conn.execute("update orchestrator_barrier set status=?, updated_at=? where barrier_id=?", (CANCELLED, ts, barrier_id))
            return {**_payload(r, results, CANCELLED, r["pending_tasks"]), "reason": reason, "duplicate": False}
        payload = await self.store.atx(tx)
        if payload and not payload["duplicate"]:
            self._publish(payload)
        return payload

    async def get(self, barrier_id: str) -> dict[str, Any] | None:
        rows = await self.store.atx(lambda c: c.execute(
            "select * from orchestrator_barrier where barrier_id=?", (barrier_id,)).fetchall())
        if not rows:
            return None
        r = rows[0]
        return {**_payload(r, json.loads(r["results_json"]), r["status"], r["pending_tasks"]),
                "created_at": r["created_at"], "updated_at": r["updated_at"]}

    async def for_run(self, parent_run_id: str) -> list[dict[str, Any]]:
        rows = await self.store.atx(lambda c: c.execute(
            "select barrier_id from orchestrator_barrier where parent_run_id=? order by created_at", (parent_run_id,)).fetchall())
        return [b for r in rows if (b := await self.get(r["barrier_id"]))]

    async def is_ready(self, barrier_id: str) -> bool:
        b = await self.get(barrier_id)
        return bool(b and b["status"] in TERMINAL)
