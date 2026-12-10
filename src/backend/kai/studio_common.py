"""PTM-11: helpers shared by Skill Studio and the agent studio (`teams/`): unsafe-regex and secret checks, and the work-board job
context. Pure code; `skillstudio.lint` and `skillstudio.service` import these, so their behaviour is unchanged."""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import re
import time
import uuid

from .approvals import scan_injection  # noqa: F401 - re-exported: one place to import the injection check from

SECRETS = re.compile(
    r"(sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|xox[baprs]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?i:(?:api[_-]?key|password|passwd|secret|token)\s*[:=]\s*['\"]?[^\s'\"]{6,}))")
_QGROUP = re.compile(r"\(([^()]*)\)\s*[+*]")


def has_secret(text: str) -> bool:
    return bool(SECRETS.search(text or ""))


def unsafe_regex(pat: str) -> bool:
    """Heuristic for catastrophic backtracking (a quantified group that itself repeats, or overlapping alternatives): never run such a pattern."""
    for m in _QGROUP.finditer(pat):
        inner = m.group(1)
        if re.search(r"[+*]|\{\d*,\d*\}", inner):
            return True
        alts = inner.split("|")
        if len(alts) > 1 and any(a != b and b.startswith(a) for a in alts for b in alts):
            return True
    return False


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


@contextlib.asynccontextmanager
async def job_context(jobs: dict, title: str, kind: str, *, prefix: str, clock=time.monotonic, keep: int = 20):
    """One work-board job row: `jobs[id]` with step, started, finished, error and a `set(step)` helper; failures are recorded then re-raised."""
    jid = f"{prefix}-{uuid.uuid4().hex[:8]}"
    job = {"id": jid, "title": title, "kind": kind, "status": "running", "step": "starting", "started": clock(), "task": asyncio.current_task(),
           "finished": None, "error": "", "started_iso": _now(), "updated_iso": _now()}
    jobs[jid] = job
    job["set"] = lambda s: job.update(step=s, updated_iso=_now())
    try:
        yield job
        job["status"] = "done"
    except asyncio.CancelledError:
        job["status"] = "failed"
        job["error"] = "cancelled"
        raise
    except BaseException as e:   # noqa: BLE001 - record any failure on the job row, then re-raise it unchanged
        job["status"], job["error"] = "failed", str(e)[:200]
        raise
    finally:
        job["finished"], job["updated_iso"] = clock(), _now()
        job["task"] = None
        for old in sorted((j for j in jobs.values() if j["finished"]), key=lambda j: j["finished"])[:-keep]:
            jobs.pop(old["id"], None)
