"""Multi-agent write delegation: scratchpad isolation, barrier join, one merged change set (RT-07, PRT-11, PRF-42).

`MultiAgentDelegator.delegate_subtasks` runs each subtask's `runner_fn(subtask, scratchpad)` in its own scratchpad,
seeded from the baseline folder, at most `max_parallel` at a time, and reports each finish to a barrier. The delegator
never writes the workspace: it returns the merged change set and its diff. The caller sends that to the user as ONE
review card through the executor:

    tool, args = review_call(result, workspace=ws, summary="...")
    await executor.execute(tool, args, ctx, tracker)        # opens the review; approving it runs `apply_changes`

`APPLY_TOOL` is the WRITE_LOCAL tool `register_apply_tool` registers (PRF-51) with `apply_changes` as its handler, confined
to the configured workspace folders, preview = the diff. It is tagged internal (never offered to a model: only `review_call`
callers use it, so it needs no catalog card) and always_review (one review card, whatever the autonomy level).

Conflicts are judged by content: two subtasks that changed the same path to different bytes (or one deleted it while
another rewrote it) conflict; two that wrote the same bytes do not. Conflicting paths are left out of the merge.

Cancellation: cancelling the awaiting task cancels every running subtask, marks the barrier `cancelled`, and re-raises.
"""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from . import aio
from .errors import Validation
from .orchestrator_barrier import BarrierManager
from .scratchpad import Scratchpad, file_diff, validate_id
from .tools_registry import ALWAYS_REVIEW_TAG, INTERNAL_TAG, Risk, Tool

log = logging.getLogger(__name__)

APPLY_TOOL = "workspace_apply_changes"
Runner = Callable[[dict[str, Any], Scratchpad], Awaitable[Any]]


class MultiAgentDelegator:
    def __init__(self, barriers: BarrierManager, *, scratch_root: Path | str | None = None, max_parallel: int = 4):
        if max_parallel < 1:
            raise ValueError("max_parallel must be at least 1")
        self.barriers = barriers
        self.scratch_root = scratch_root
        self.max_parallel = max_parallel

    def _prepare(self, parent_run_id: str, ids: list[str], baseline_dir: Path | str | None) -> tuple[dict[str, Scratchpad], Path | None]:
        """Blocking: make one scratchpad per subtask, each seeded from the baseline when there is one."""
        base = Path(baseline_dir).resolve() if baseline_dir is not None else None
        pads: dict[str, Scratchpad] = {}
        for sid in ids:
            pad = Scratchpad(parent_run_id, sid, root=self.scratch_root)
            if base is not None:
                pad.seed(base)
            pads[sid] = pad
        return pads, base

    async def delegate_subtasks(self, parent_run_id: str, subtasks: list[dict[str, Any]], runner_fn: Runner,
                                baseline_dir: Path | str | None = None) -> dict[str, Any]:
        ids = [validate_id(s["id"], "subtask id") for s in subtasks]
        barrier_id = await self.barriers.create(parent_run_id, ids)
        try:
            pads, base = await aio.run_blocking(self._prepare, parent_run_id, ids, baseline_dir)
        except BaseException:
            await asyncio.shield(self.barriers.cancel(barrier_id, "setup failed"))
            raise
        gate = asyncio.Semaphore(self.max_parallel)

        async def run_one(subtask: dict[str, Any]) -> None:
            sid = str(subtask["id"])
            async with gate:
                try:
                    outcome = await runner_fn(subtask, pads[sid])
                except Exception as exc:  # noqa: BLE001 - one subtask's failure is its barrier result, not the parent's crash
                    log.warning("subtask %s failed", sid, exc_info=True)
                    await self.barriers.task_completed(barrier_id, sid, success=False, result={"error": str(exc)[:500]})
                    return
            await self.barriers.task_completed(barrier_id, sid, success=True, result=outcome)

        tasks = [asyncio.create_task(run_one(s)) for s in subtasks]
        try:
            await asyncio.gather(*tasks)
        except BaseException as exc:   # cancelled (or a barrier write failed): stop the rest, never leave it pending
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            why = "parent cancelled" if isinstance(exc, asyncio.CancelledError) else "delegation failed"
            await asyncio.shield(self.barriers.cancel(barrier_id, why))
            raise

        barrier = await self.barriers.get(barrier_id) or {}
        merged = await aio.run_blocking(merge_changes, pads, base)
        return {
            "parent_run_id": parent_run_id,
            "barrier_id": barrier_id,
            "barrier_status": barrier.get("status", "unknown"),
            "subtask_results": barrier.get("results", {}),
            **merged,
        }


def merge_changes(pads: dict[str, Scratchpad], base: Path | None) -> dict[str, Any]:
    """Merge every scratchpad's change set. Returns `changes` (path -> subtask ids), `conflicts` (path -> subtask ids),
    `files` (path -> new text, or None for a deletion; conflicts left out), `combined_diff` and `has_conflicts`."""
    by_path: dict[str, dict[str, str | None]] = {}
    for sid, pad in pads.items():
        for rel, digest in pad.changes().items():
            by_path.setdefault(rel, {})[sid] = digest
    conflicts = {rel: sorted(v) for rel, v in by_path.items() if len(set(v.values())) > 1}
    files: dict[str, str | None] = {}
    chunks: list[str] = []
    for rel in sorted(by_path):
        if rel in conflicts:
            continue
        sid = sorted(by_path[rel])[0]
        pad = pads[sid]
        if by_path[rel][sid] is None:
            files[rel] = None
        else:
            files[rel] = pad.read_file(rel)
        chunks.append(file_diff(rel, base, pad.scratch_dir))
    return {
        "changes": {rel: sorted(v) for rel, v in sorted(by_path.items())},
        "conflicts": conflicts,
        "has_conflicts": bool(conflicts),
        "files": files,
        "combined_diff": "".join(chunks),
    }


def review_call(result: dict[str, Any], *, workspace: Path | str, summary: str = "") -> tuple[str, dict[str, Any]]:
    """The `(tool, args)` for ONE executor call that proposes the merged change set as a single review card.
    Refuses (ValueError) when there is nothing to apply or the subtasks conflict: a person must pick first."""
    if result.get("has_conflicts"):
        raise ValueError(f"subtasks conflict on {sorted(result.get('conflicts', {}))}; resolve before proposing")
    if not result.get("files"):
        raise ValueError("no changes to propose")
    return APPLY_TOOL, {"workspace": str(workspace), "files": dict(result["files"]),
                        "diff": result.get("combined_diff", ""), "summary": summary,
                        "run_id": result.get("parent_run_id", "")}


def apply_changes(workspace: str, files: dict[str, str | None], diff: str = "", summary: str = "", run_id: str = "") -> str:
    """Handler for `APPLY_TOOL` (runs only after the review is approved, inside the executor). Writes or deletes each
    path, confined to `workspace`. Returns a one-line receipt."""
    root = Path(workspace).resolve()
    targets: list[tuple[Path, str | None]] = []
    for rel, text in files.items():
        p = (root / rel).resolve()
        try:
            if not p.relative_to(root).parts:
                raise ValueError(rel)
        except ValueError as err:
            raise ValueError(f"path outside the workspace: {rel}") from err
        targets.append((p, text))
    written = deleted = 0
    for p, text in targets:
        if text is None:
            if p.is_file():
                p.unlink()
                deleted += 1
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            written += 1
    return f"applied {written} file(s), deleted {deleted} in {root}"


class ApplyArgs(BaseModel):
    workspace: str
    files: dict[str, str | None]
    diff: str = ""
    summary: str = ""
    run_id: str = ""


def _writable(root: Path) -> bool:
    return root.is_dir() and os.access(root, os.W_OK)


def _preview(args: dict) -> str:
    """The review card: what the change set does, then the merged diff itself (what the user approves)."""
    files = args.get("files") or {}
    head = str(args.get("summary") or "").strip() or f"Apply changes to {len(files)} file(s)"
    return f"{head}{chr(10)}{chr(10)}{str(args.get('diff') or '')[:20000]}"


def register_apply_tool(registry, roots: Iterable[Path | str]) -> Tool | None:
    """Register `APPLY_TOOL` (PRF-51). The handler only writes inside one of `roots` (a review row names its workspace; a
    path outside every root is refused). Probe: every root is a writable folder, else the tool is not registered (ADR-008 D5)."""
    allowed = [Path(r).resolve() for r in roots]

    def handler(workspace: str, files: dict, diff: str = "", summary: str = "", run_id: str = "") -> str:
        ws = Path(workspace).resolve()
        if not any(ws == r or r in ws.parents for r in allowed):
            raise Validation(f"{workspace} is not a workspace folder Kai may change", "Use the configured workspace folder")
        return apply_changes(str(ws), files, diff, summary, run_id)

    tool = Tool(APPLY_TOOL, "Apply a reviewed, merged change set (files written or deleted) to the workspace folder.",
                ApplyArgs, Risk.WRITE_LOCAL, handler, tags=(INTERNAL_TAG, ALWAYS_REVIEW_TAG), preview_fn=_preview)
    return registry.register(tool, replace=True, probe=lambda: bool(allowed) and all(_writable(r) for r in allowed),
                             degraded_reason="the workspace folder is missing or not writable")
