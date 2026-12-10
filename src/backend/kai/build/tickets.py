"""The BMAD ticket tree as a kanban board (SPEC-build BD-T1 / PBD-02).

Read-only: board state comes from BMAD's own `tickets.py status` (JSON on stdout, shape captured in the PBD-00 spike,
`docs/analysis/ANALYSIS-bmad-spike-2026-12-02.md`). The only write is `mark`, which also goes through BMAD's script, so
Kai never edits the ticket files itself. Parsing is defensive: BMAD v7 is new and only part of its schema is documented."""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .. import aio
from ..errors import AppError

SCRIPT = Path("_bmad") / "method" / "scripts" / "tickets.py"
COLUMNS = (("backlog", "Backlog"), ("in-progress", "In progress"), ("review", "Review"), ("blocked", "Blocked"), ("done", "Done"), ("dropped", "Dropped"))
_COLUMN_IDS = {c for c, _ in COLUMNS}
STATUS_COLUMN = {"draft": "backlog", "ready-for-dev": "backlog", "": "backlog", "in-progress": "in-progress", "in-review": "review", "built": "review",
                 "blocked": "blocked", "done": "done", "dropped": "dropped"}
MARK_STATUSES = ("draft", "ready-for-dev", "in-progress", "in-review", "built", "done", "blocked", "dropped")
CARD_KEYS = ("ref", "epic", "title", "status", "type", "risk", "hitl", "after", "blocked_reason", "file")

Runner = Callable[..., Awaitable[Any]]


class BoardError(AppError):
    """The ticket tree could not be read or changed (not set up, script failed, output not understood)."""


def column_for(ticket: dict) -> str:
    """Plan status decides the column; BMAD's own `state` is the fallback for a status we do not know yet."""
    status = ticket.get("status") or ""
    if status in STATUS_COLUMN:
        return STATUS_COLUMN[status]
    state = ticket.get("state")
    return state if state in _COLUMN_IDS else "backlog"


def parse_status(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("tickets"), list):
        raise BoardError("ticket status is not in the expected shape")
    cols: dict[str, list[dict]] = {c: [] for c, _ in COLUMNS}
    blocked = []
    for t in data["tickets"]:
        if not isinstance(t, dict):
            continue
        card = {k: t.get(k, [] if k == "after" else "") for k in CARD_KEYS}
        card["hitl"] = bool(t.get("hitl"))
        col = column_for(t)
        cols[col].append(card)
        if col == "blocked":
            blocked.append({"ref": card["ref"], "reason": card["blocked_reason"]})
    live = sum(len(v) for k, v in cols.items() if k != "dropped")          # a dropped ticket is not work left to do
    done = len(cols["done"])
    return {
        "initiative": data.get("folder", ""),
        "columns": [{"id": c, "title": title, "cards": cols[c]} for c, title in COLUMNS],
        "total": live, "done": done, "progress": round(done / live, 3) if live else 0.0, "complete": bool(live) and done == live,
        "ready": [str(r) for r in data.get("ready_entries") or []],
        "blocked": blocked,
        "problems": [*(data.get("unpinned_after") or []), *(data.get("undeclared_after") or []), *(data.get("order_conflict") or [])],
        "open_questions": int(data.get("open_questions_count") or 0),
    }


def _script(workspace: str | Path) -> Path:
    p = Path(workspace) / SCRIPT
    if not p.exists():
        raise BoardError(f"BMAD is not set up in {workspace} ({SCRIPT} is missing); run the bootstrap step first")
    return p


def _argv(workspace: str | Path, *tail: str) -> list[str]:
    return ["uv", "run", str(_script(workspace)), "--project-root", str(workspace), *tail]


async def read_board(workspace: str | Path, *, run: Runner | None = None, timeout_s: float = 60) -> dict[str, Any]:
    res = await (run or aio.run_process)(_argv(workspace, "status"), cwd=str(workspace), timeout=timeout_s)
    if res.returncode != 0:
        raise BoardError(f"tickets.py status exited {res.returncode}: {res.stderr.strip()[:300]}")
    try:
        data = json.loads(res.stdout)
    except ValueError as e:
        raise BoardError("tickets.py status output is not JSON") from e
    if isinstance(data, dict) and "ready_entries" not in data:
        data["ready_entries"] = await _ready_refs(workspace, run, timeout_s)
    return parse_status(data)


async def _ready_refs(workspace: str | Path, run: Runner | None, timeout_s: float) -> list[str]:
    """Newer BMAD no longer puts `ready_entries` in `status`; what can be built now is `next` -> `ready_to_start` (found live: PTM-61)."""
    res = await (run or aio.run_process)(_argv(workspace, "next"), cwd=str(workspace), timeout=timeout_s)
    if res.returncode != 0:
        raise BoardError(f"tickets.py next exited {res.returncode}: {res.stderr.strip()[:300]}")
    try:
        nxt = json.loads(res.stdout)
    except ValueError as e:
        raise BoardError("tickets.py next output is not JSON") from e
    rows = nxt.get("ready_to_start") if isinstance(nxt, dict) else None
    return [str(r["ref"]) for r in rows or [] if isinstance(r, dict) and r.get("ref")]


async def mark(workspace: str | Path, ref: str, status: str, *, blocked: str = "", run: Runner | None = None, timeout_s: float = 60) -> None:
    """Set a ticket's status through BMAD (`tickets.py mark`); `blocked` sets the reason, without it BMAD clears it."""
    if status not in MARK_STATUSES:
        raise BoardError(f"unknown ticket status: {status}")
    tail = ["mark", ref, status, *(["--blocked", blocked] if blocked else [])]
    res = await (run or aio.run_process)(_argv(workspace, *tail), cwd=str(workspace), timeout=timeout_s)
    if res.returncode != 0:
        raise BoardError(f"tickets.py mark {ref} {status} exited {res.returncode}: {res.stderr.strip()[:300]}")
