"""The work board (PW-01..03 / W-*): one list of everything that is running, waiting or just finished, from every source.

Each long-running job type keeps its own storage and its own cancel; this module only READS them into one shape so the UI can show
"Running now" everywhere (the dock, the Today strip, the chat card) and so a user can always see that something is happening, which step
it is on, how long it has run, and cancel it. A new job type must add a provider here; `tests/test_work.py` fails when a new table with a
`status` column is not classified, so a job cannot be added silently.

Row: {source, kind, id, key, title, status (queued|running|waiting|done|failed|cancelled), step, progress (0..1 or None), started, updated,
finished, session, link (UI route), cancel (bool), steps [{step, at}]}."""

import datetime
import json
import logging
import sqlite3
from collections.abc import Awaitable, Callable

from fastapi import APIRouter

from . import aio
from .errors import Conflict, NotFound
from .xcall import xcall

log = logging.getLogger("kai.work")
ACTIVE = ("queued", "running", "waiting")
TERMINAL = ("done", "failed", "cancelled")
RECENT_SECONDS, MAX_ROWS = 90, 40

# `paused` waits for the user; `stalled` and `max_steps` are runs that stopped (resumable from their own page), not work in progress.
# Keys = `runs.RunStatus` (closed set, AG-3); test_work pins the coverage. Unknown -> failed.
_RUN_STATUS = {
    "running": "running",
    "awaiting_plan": "waiting",
    "awaiting_review": "waiting",
    "needs_user": "waiting",
    "paused": "waiting",
    "stalled": "failed",
    "max_steps": "failed",
    "done": "done",
    "error": "failed",
    "cancelled": "cancelled",
}
ABANDONED_AFTER = datetime.timedelta(hours=24)  # a run that has waited a day for an answer is no longer "needs you"
_RUN_LINK = {"browser": "/browser", "desktop": "/computer"}
_DELEGATE_STATUS = {
    "queued": "queued",
    "running": "running",
    "done": "done",
    "failed": "failed",
    "budget_exceeded": "failed",
    "cancelled": "cancelled",
    "interrupted": "failed",
}
_TASK_STATUS = {
    "Queued": "queued",
    "Planning": "running",
    "Running": "running",
    "Review": "running",
    "AwaitingApproval": "waiting",
    "Done": "done",
    "Failed": "failed",
}
_DOWNLOAD_STATUS = {"running": "running", "done": "done", "error": "failed", "cancelled": "cancelled"}


def row(
    source: str,
    kind: str,
    id,
    title: str,
    status: str,
    *,
    step: str = "",
    progress: float | None = None,
    started: str | None = None,
    updated: str | None = None,
    session: str | None = None,
    link: str = "/activity",
    cancel: bool = False,
    steps: list | None = None,
    plan: list | None = None,
    plan_status: dict | None = None,
) -> dict:
    finished = updated if status in TERMINAL else None
    out = {
        "source": source,
        "kind": kind,
        "id": id,
        "key": f"{source}:{id}",
        "title": " ".join(str(title).split())[:120],
        "status": status,
        "step": step,
        "progress": progress,
        "started": started,
        "updated": updated,
        "finished": finished,
        "session": session,
        "link": link,
        "cancel": cancel and status in ACTIVE,
        "steps": steps or [],
    }
    if plan:  # a planned job (chat sub-questions): the card shows a per-item checklist (PI-66)
        out["plan"], out["plan_status"] = plan, plan_status or {}
    return out


def tree_fields(tree: dict) -> dict:
    """Task-tree JSON (`agent_run.plan` of a decomposed chat turn) -> work-row fields: unique labels, per-label status, steps with
    finish times, `Step k/n: ...` text and progress."""
    labels, status, steps, seen = [], {}, [], {}
    for n in tree.get("nodes") or []:
        base = ("↳ " if n.get("parent") else "") + str(n.get("question", ""))[:110]
        seen[base] = seen.get(base, 0) + 1
        label = base if seen[base] == 1 else f"{base} ({seen[base]})"
        labels.append(label)
        status[label] = n.get("status", "todo")
        if n.get("at"):
            steps.append({"step": label, "at": n["at"]})
    fin = sum(1 for s in status.values() if s in ("done", "empty", "failed", "skipped"))
    running = [lb for lb in labels if status[lb] in ("running", "expanding")]   # AG-10: expanding = still working
    step = f"Step {fin + 1}/{len(labels)}: {running[0]}" if running and labels else ""
    return {"plan": labels, "plan_status": status, "steps": steps, "step": step, "progress": (fin / len(labels)) if labels else None}


def barrier_progress(st, run_ids: list[str]) -> dict[str, dict]:
    """PRF-51: the newest fork-join barrier of each run (`orchestrator_barrier`, written by the tree runner as nodes finish):
    run id -> {status, done, total}. The same counts the `barrier_progress` event carries; read here because the board is
    rebuilt from the database every pump tick. No table yet (no tree ran) = no rows."""
    if not run_ids:
        return {}
    marks = ",".join("?" * len(run_ids))
    try:
        rows = st.conn.execute(
            f"select parent_run_id, status, total_tasks, pending_tasks from orchestrator_barrier where parent_run_id in ({marks}) "
            "order by created_at", list(run_ids)).fetchall()
    except sqlite3.OperationalError:
        return {}
    out: dict[str, dict] = {}
    for b in rows:   # oldest first: the newest barrier of a run wins
        total = int(b["total_tasks"] or 0)
        out[b["parent_run_id"]] = {"status": b["status"], "done": total - int(b["pending_tasks"] or 0), "total": total}
    return out


# ---- providers (sync, cheap reads; the event pump runs them on the blocking pool) --------------------------------------


def run_rows(st, now: datetime.datetime | None = None) -> list[dict]:
    now = now or datetime.datetime.now(datetime.UTC)
    out = []
    runs = st.conn.execute(
        "select id,kind,goal,status,session_id,origin,steps,created,updated,reason,plan from agent_run order by updated desc limit 40"
    ).fetchall()
    barriers = barrier_progress(st, [r["id"] for r in runs if r["kind"] == "chat" and r["plan"]])
    for r in runs:
        status = _RUN_STATUS.get(r["status"], "failed")   # AG-3: an unknown status never shows as "needs you"
        origin = r["origin"] or ""
        session = r["session_id"] or (origin[5:] if origin.startswith("chat:") else None)
        link = _RUN_LINK.get(r["kind"]) or (f"/chat/{session}" if session else "/activity")
        if status == "waiting" or (status == "failed" and r["reason"]):   # a stalled run says why it stopped
            step = r["reason"] or ""
        else:
            step = f"{r['steps']} steps so far" if r["steps"] else ""
        upd = _parse(r["updated"])
        if status == "waiting" and upd is not None and now - upd > ABANDONED_AFTER:
            status, step = "cancelled", "no answer for 24 hours"
        extra = {}
        if r["kind"] == "chat" and r["plan"]:
            try:
                tf = tree_fields(json.loads(r["plan"]))
            except (ValueError, AttributeError, TypeError):
                tf = {}
            if tf.get("plan"):
                extra = {"plan": tf["plan"], "plan_status": tf["plan_status"], "steps": tf["steps"], "progress": tf["progress"]}
                step = tf["step"] or step
                b = barriers.get(r["id"])
                if b and b["total"] and status == "running":   # PRF-51: the barrier counts the planned sub-tasks as they finish
                    extra["progress"] = b["done"] / b["total"]
                    step = step or f"{b['done']}/{b['total']} sub-tasks finished"
        out.append(
            row(
                "runs",
                r["kind"],
                r["id"],
                r["goal"],
                status,
                step=step,
                started=r["created"],
                updated=r["updated"],
                session=session,
                link=link,
                cancel=True,
                **extra,
            )
        )
    return out


def stock_rows(reviews) -> list[dict]:
    from .stockreview.service import STEP_PROGRESS  # noqa: PLC0415 - the stock package is optional at import time

    status_of = {"queued": "queued", "running": "running", "done": "done", "failed": "failed", "cancelled": "cancelled", "interrupted": "failed"}
    out = []
    for r in reviews.list(40):
        status = status_of.get(r["status"], "failed")
        steps = r.get("steps") or []
        out.append(
            row(
                "stocks",
                "stock",
                r["id"],
                f"Stock review: {r.get('name') or r['query']}",
                status,
                step=r.get("step") or "",
                progress=STEP_PROGRESS.get(r.get("step") or "") if status in ("queued", "running") else (1.0 if status == "done" else None),
                started=steps[0]["at"] if steps else r["created_at"],
                updated=r.get("finished_at") or (steps[-1]["at"] if steps else r["created_at"]),
                session=r.get("session"),
                link=f"/chat/{r['session']}" if r.get("session") else "/activity",
                cancel=True,
                steps=steps,
            )
        )
    return out


_STUDY_STATUS = {
    "scoping": "running",
    "waiting": "waiting",
    "researching": "running",
    "outlining": "running",
    "writing": "running",
    "practice": "running",
    "done": "done",
    "failed": "failed",
    "cancelled": "cancelled",
    "interrupted": "failed",
}
_STUDY_MODULE = {"todo": "todo", "writing": "running", "ready": "done", "failed": "failed"}


def study_rows(studies) -> list[dict]:
    """Study courses (PST-03 / ST-5.5): the per-module checklist is the plan; the step line says which lesson is being written."""
    out = []
    for c in studies.board(40):
        status = _STUDY_STATUS.get(c["status"], "failed")
        labels, plan_status, seen = [], {}, {}
        for m in c.get("modules") or []:
            base = str(m["title"])[:110]
            seen[base] = seen.get(base, 0) + 1
            label = base if seen[base] == 1 else f"{base} ({seen[base]})"
            labels.append(label)
            plan_status[label] = _STUDY_MODULE.get(m.get("status"), "todo")
        r = (
            row(
                "study",
                "study",
                c["id"],
                f"Study course: {c.get('subject') or c['topic']}",
                status,
                step=c.get("step") or "",
                progress=c.get("progress") if status in ACTIVE else (1.0 if status == "done" else None),
                started=c["created"],
                updated=c.get("finished") or c["updated"],
                session=c.get("session"),
                link=f"/study/{c['id']}",
                cancel=True,
                plan=labels,
                plan_status=plan_status,
            )
        )
        r["resume"] = c["status"] in ("failed", "interrupted")
        r["cost"] = c.get("cost") or 0.0
        out.append(r)
    return out


_BLOG_STATUS = {
    "scoping": "running",
    "researching": "running",
    "visuals": "running",
    "coding": "running",
    "writing": "running",
    "editing": "running",
    "ready": "done",
    "failed": "failed",
    "cancelled": "cancelled",
    "interrupted": "failed",
}
BLOG_PLAN = ["researching", "visuals", "coding", "writing", "editing"]
BLOG_STAGE_LABEL = {"researching": "Research", "visuals": "Diagrams & image prompts", "coding": "Code samples", "writing": "Draft", "editing": "Editor pass"}


_RESEARCH_STATUS = {
    "scoping": "running",
    "planning": "running",
    "researching": "running",
    "synthesizing": "running",
    "reviewing": "running",
    "awaiting_plan": "waiting",
    "paused": "waiting",
    "ready": "done",
    "failed": "failed",
    "interrupted": "failed",
    "cancelled": "cancelled",
}


def research_progress(r: dict) -> float:
    """0..1 across the pipeline: plan 5%, questions up to 65%, sections up to 95%, summary the rest."""
    units, outline = r.get("units") or [], r.get("outline") or []
    if r["status"] == "ready":
        return 1.0
    fin = sum(1 for u in units if u["status"] in ("done", "empty", "failed"))
    if r["status"] in ("synthesizing", "reviewing") or (outline and fin == len(units) and r["sections_done"]):
        sec = len(r.get("sections_done") or []) / max(1, len(outline))
        return 0.65 + 0.3 * sec if r["status"] != "reviewing" else 0.96
    if units:
        return 0.05 + 0.6 * (fin / len(units))
    return 0.03


def _research_title(r: dict) -> str:
    t = r.get("title") or r["topic"]
    return t if t.lower().startswith("research") else f"Research: {t}"


def research_rows(reports) -> list[dict]:
    """Deep research reports (PR-10): the sections are the checklist; the step line says which question or section is being worked on."""
    try:
        items = reports.board(40)
    except Exception:  # noqa: BLE001 - a broken provider never hides the others
        return []
    out = []
    for r in items:
        status = _RESEARCH_STATUS.get(r["status"], "failed")
        by_unit = {u["id"]: u for u in r.get("units") or []}
        done = set(r.get("sections_done") or [])
        first_open = next((s["id"] for s in r.get("outline") or [] if s["id"] not in done), None)
        labels, plan_status, seen = [], {}, {}
        for s in r.get("outline") or []:
            base = str(s["title"])[:110]
            seen[base] = seen.get(base, 0) + 1
            label = base if seen[base] == 1 else f"{base} ({seen[base]})"
            labels.append(label)
            running = any(by_unit.get(x, {}).get("status") == "running" for x in s["units"]) or (r["status"] == "synthesizing" and s["id"] == first_open)
            plan_status[label] = "done" if s["id"] in done else "running" if running and status == "running" else "todo"
        row_ = row(
            "research", "research", r["id"], _research_title(r), status,
            step=r.get("step") or r["status"], progress=research_progress(r) if status in ACTIVE or status == "done" else None,
            started=r["created_at"], updated=r["updated_at"], session=r["session"] or None, link=f"/research/{r['id']}", cancel=True,
            plan=labels, plan_status=plan_status,
        )
        row_["cost"] = r.get("cost") or 0.0
        row_["pause"] = status == "running"
        row_["resume"] = r["status"] in ("paused", "failed", "interrupted", "awaiting_plan")
        if r["status"] == "awaiting_plan":
            row_["resume_label"] = "Approve plan"
        if r.get("error"):
            row_["error"] = r["error"]
        out.append(row_)
    return out


_BUILD_STATUS = {
    "queued": "running", "running": "running", "awaiting_approval": "waiting", "paused": "waiting", "blocked": "failed",
    "failed": "failed", "interrupted": "failed", "done": "done", "cancelled": "cancelled",
}
BUILD_PHASES = (("bootstrap", "Set up"), ("brief", "Brief"), ("prd", "PRD"), ("ux", "UX"), ("architecture", "Architecture"),
                ("stories", "Stories"), ("build", "Build"), ("verify", "Verify"), ("deliver", "Deliver"))


def _build_phases(flags: dict) -> list[tuple[str, str]]:
    return [(k, v) for k, v in BUILD_PHASES if k != "ux" or flags.get("ux")]


def build_progress(b: dict) -> float:
    """0..1: every phase is an equal step; inside the build phase the finished stories fill its step."""
    if b["status"] == "done":
        return 1.0
    flags = b.get("flags") or {}
    phases = _build_phases(flags)
    done = set(flags.get("done") or [])
    units = float(sum(1 for k, _ in phases if k in done))
    st = flags.get("stories") or {}
    if b.get("phase") == "build" and st.get("total"):
        units += st["done"] / st["total"]
    return min(0.99, max(0.02, units / len(phases)))


def build_rows(builds) -> list[dict]:
    """BMAD build jobs (PBD-07): the phases are the checklist; a gate or stop reason shows on the row."""
    try:
        items = builds.list(40)
    except Exception:  # noqa: BLE001 - a broken provider never hides the others
        return []
    out = []
    for b in items:
        status = _BUILD_STATUS.get(b["status"], "failed")
        flags = b.get("flags") or {}
        phases, done = _build_phases(flags), set(flags.get("done") or [])
        labels = [v for _, v in phases]
        plan_status = {v: "done" if k in done else "running" if k == b["phase"] and status in ("running", "waiting") else "todo" for k, v in phases}
        title = b["title"] if b["title"].lower().startswith("build") else f"Build: {b['title']}"
        row_ = row(
            "build", "build", b["id"], title, status, step=b.get("step") or b["status"],
            progress=build_progress(b) if status in ACTIVE or status == "done" else None,
            started=b["created_at"], updated=b["updated_at"], session=b.get("session") or None, link=f"/build/{b['id']}",
            cancel=b["status"] in ("queued", "running", "awaiting_approval", "paused"), plan=labels, plan_status=plan_status,
        )
        row_["cost"] = b.get("cost") or 0.0
        row_["pause"] = b["status"] in ("queued", "running")
        row_["resume"] = b["status"] in ("awaiting_approval", "paused", "blocked", "failed", "interrupted")
        if b["status"] == "awaiting_approval":
            row_["resume_label"] = "Approve"
        elif row_["resume"]:
            row_["resume_label"] = "Resume"
        if b.get("error"):
            row_["error"] = b["error"]
        out.append(row_)
    return out


def build_work_controls(svc):
    """cancel / resume / pause callbacks for the board; `svc` is the BuildService."""
    async def cancel(bid: str):
        return await svc.cancel(bid)

    async def resume(bid: str):
        return await (svc.approve(bid) if svc.get(bid)["status"] == "awaiting_approval" else svc.resume(bid))

    async def pause(bid: str):
        return await svc.pause(bid)
    return cancel, resume, pause


def skill_rows(studio) -> list[dict]:
    """Skill Studio runs (PSK-18): drafting, changing and trying a skill. The step line says what is being checked now."""
    out = []
    for j in list(studio.jobs.values()):
        status = {"running": "running", "done": "done"}.get(j["status"], "failed")
        r = row("skill", "skill", j["id"], j["title"], status, step=j["step"] if status == "running" else (j.get("error") or ""),
                started=j["started_iso"], updated=j["updated_iso"], link="/skills", cancel=status == "running")
        if j.get("error") and status == "failed":
            r["error"] = j["error"]
        out.append(r)
    return out


_TEAM_STATUS = {"planning": "running", "awaiting_plan": "waiting", "running": "running", "done": "done", "partial": "done",
                "failed": "failed", "cancelled": "cancelled"}
_TEAM_MEMBER_STATUS = {"queued": "queued", "running": "running", "done": "done", "failed": "failed", "cancelled": "cancelled", "skipped": "done"}


def team_rows(teams) -> list[dict]:
    """Team runs (PTM-22): one row for the run and one per member (drafted ones are tagged). Cancelling the run cancels the members."""
    out = []
    for r in teams.list_runs(limit=40):
        status = _TEAM_STATUS.get(r["status"], "failed")
        members = teams.members(r["run_id"])
        done = sum(1 for m in members if m["status"] in ("done", "skipped"))
        step = r["step"] or (f"{done} of {len(members)} agents done" if members else "")
        if r["status"] == "partial":
            step = f"finished with missing parts ({done} of {len(members)} agents)"
        row_ = row("teams", "team", r["run_id"], "Team: " + r["task_text"], status, step=step, progress=(done / len(members)) if members else None,
                   started=r["created_at"], updated=r["updated_at"], session=r["chat_id"] or None, link="/activity", cancel=True)
        if r["error"]:
            row_["error"] = r["error"]
        out.append(row_)
        for m in members:
            tag = " (drafted)" if m["origin"] == "drafted" else ""
            out.append(row("teams", "team_member", f"{r['run_id']}:{m['role_id']}", f"{m['role_id']}{tag}", _TEAM_MEMBER_STATUS.get(m["status"], "failed"),
                           step=m["step"], started=m["started_at"], updated=m["ended_at"] or m["started_at"] or r["updated_at"], link="/activity"))
    return out


def blog_rows(blogs) -> list[dict]:
    """Technical blog posts (PBW-13): the five pipeline stages are the checklist; the step line says what is being done now."""
    try:
        posts = blogs.board(40)
    except Exception:  # noqa: BLE001 - a broken provider never hides the others
        return []
    out = []
    for b in posts:
        status = _BLOG_STATUS.get(b["status"], "failed")
        done = set(b.get("stage_done") or [])
        plan_status = {BLOG_STAGE_LABEL[s]: ("done" if s in done else "running" if s == b["status"] else "todo") for s in BLOG_PLAN}
        progress = (1.0 if status == "done" else (len(done) + 0.5) / len(BLOG_PLAN) if status == "running" else None)
        r = row(
            "blog",
            "blog",
            b["id"],
            b["title"] or f"Technical blog: {b['topic']}",
            status,
            step=b.get("step") or b["status"],
            progress=min(progress, 0.95) if progress is not None and status == "running" else progress,
            started=b["created_at"],
            updated=b["updated_at"],
            session=b["session"] or None,
            link=f"/blog/{b['id']}",
            cancel=True,
            plan=[BLOG_STAGE_LABEL[s] for s in BLOG_PLAN],
            plan_status=plan_status,
        )
        r["cost"] = b.get("cost") or 0.0
        r["resume"] = b["status"] in ("failed", "interrupted")
        if b["error"]:
            r["error"] = b["error"]
        out.append(r)
    return out


def delegate_rows(delegate) -> list[dict]:
    out = []
    for j in delegate.list(40):
        status = _DELEGATE_STATUS.get(j["status"], "failed")
        out.append(
            row(
                "delegate",
                "delegate",
                j["id"],
                f"Claude Code: {j['prompt']}",
                status,
                step=j["mode"],
                started=j.get("started_at") or j["created_at"],
                updated=j.get("finished_at") or j.get("started_at") or j["created_at"],
                cancel=True,
            )
        )
    return out


def task_rows(st) -> list[dict]:
    out = []
    for t in st.conn.execute("select id,status,message,created_at,done_at from task order by id desc limit 20").fetchall():
        status = _TASK_STATUS.get(t["status"], "running")
        r = row("tasks", "task", t["id"], t["message"], status, step=t["status"], started=t["created_at"], updated=t["done_at"] or t["created_at"],
                link="/tasks", cancel=True)
        r["ref"] = f"task_{t['id']}"      # the orchestrator files its model calls under this ref
        out.append(r)
    return out


def download_rows(mgr) -> list[dict]:
    out = []
    for j in mgr.list():
        status = _DOWNLOAD_STATUS.get(j["status"], "failed")
        total = j.get("total") or 0
        out.append(
            row(
                "downloads",
                "download",
                j["id"],
                f"Download model {j['model']}",
                status,
                step=j.get("message") or "",
                progress=(min(1.0, (j.get("completed") or 0) / total) if total and status == "running" else None),
                link="/settings/models",
                cancel=True,
            )
        )
    return out


def mail_rows(sync) -> list[dict]:
    """A mailbox's first sync or backfill while it runs (incremental syncs are silent)."""
    return [row("mail", "mail", j["id"], f"Fetching mail for {j['label']}", "running", step=f"{j['stored']} messages stored",
                started=j["started"], updated=j["started"], link="/mail", cancel=True) for j in sync.jobs()]


# ---- board -------------------------------------------------------------------------------------------------------------


def _parse(ts: str | None) -> datetime.datetime | None:
    if not ts:
        return None
    try:
        d = datetime.datetime.fromisoformat(ts)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=datetime.UTC)


DISMISSED_SCHEMA = "create table if not exists work_dismissed(key text primary key, at text not null)"
HISTORY_LIMIT = 300


class WorkBoard:
    def __init__(self, recent_seconds: int = RECENT_SECONDS, clock: Callable[[], datetime.datetime] | None = None, store=None, ledger=None):
        """`store` keeps the "removed from history" marks across restarts; without one they live in memory (tests)."""
        self.recent, self.clock = recent_seconds, clock or (lambda: datetime.datetime.now(datetime.UTC))
        self._sources: dict[str, tuple[Callable[[], list[dict]], Callable[[str], Awaitable] | None]] = {}
        self._resume: dict[str, Callable[[str], Awaitable]] = {}
        self._pause: dict[str, Callable[[str], Awaitable]] = {}
        self._store, self._dismissed, self.ledger = store, set(), ledger
        if store is not None:
            with store.conn:
                store.conn.execute(DISMISSED_SCHEMA)

    def register(self, source: str, provider: Callable[[], list[dict]], cancel: Callable[[str], Awaitable] | None = None,
                 resume: Callable[[str], Awaitable] | None = None, pause: Callable[[str], Awaitable] | None = None):
        self._sources[source] = (provider, cancel)
        if resume is not None:
            self._resume[source] = resume
        if pause is not None:
            self._pause[source] = pause

    def _dismissed_keys(self) -> set[str]:
        if self._store is None:
            return self._dismissed
        return {r[0] for r in self._store.conn.execute("select key from work_dismissed")}

    def sources(self) -> list[str]:
        return list(self._sources)

    def _rows(self, include_dismissed: bool = False) -> list[dict]:
        rows = []
        for name, (provider, _) in self._sources.items():
            try:
                rows.extend(provider())
            except Exception:  # noqa: BLE001 - one broken source never hides the others
                log.warning("work source %s failed", name, exc_info=True)
        self._attach_tokens(rows)
        for r in rows:
            r["resume"] = bool(r.get("resume")) and r["source"] in self._resume and r["status"] in ("failed", "waiting")
            r["pause"] = bool(r.get("pause")) and r["source"] in self._pause and r["status"] in ("queued", "running")
        if include_dismissed:
            return rows
        gone = self._dismissed_keys()
        return [r for r in rows if r["status"] in ACTIVE or r["key"] not in gone] if gone else rows

    def _attach_tokens(self, rows: list[dict]) -> None:
        """Every job row carries `tokens`: what its model calls used, local vs Claude, from the usage ledger (ref = the job's id)."""
        if self.ledger is None or not rows:
            return
        try:
            used = self.ledger.by_ref([str(r.get("ref") or r["id"]) for r in rows])
        except Exception:  # noqa: BLE001 - tokens are a display detail; the board never fails for them
            log.warning("work tokens failed", exc_info=True)
            return
        for r in rows:
            r["tokens"] = used.get(str(r.get("ref") or r["id"]))

    def history(self, status: str = "", source: str = "", limit: int = HISTORY_LIMIT) -> list[dict]:
        """Every job of every source, newest first, with no recent-window; only what the user removed is left out."""
        epoch = datetime.datetime.min.replace(tzinfo=datetime.UTC)
        rows = [r for r in self._rows() if (not source or r["source"] == source)
                and (not status or (r["status"] in ACTIVE if status == "active" else r["status"] == status))]
        rows.sort(key=lambda r: (r["status"] not in ACTIVE, -(_parse(r.get("updated")) or _parse(r.get("started")) or epoch).timestamp()))
        return rows[: max(1, min(int(limit), 1000))]

    def dismiss(self, source: str, id) -> dict:
        """Remove one finished job from the history. The job's own output (a post, a course, a report) is not touched."""
        current = next((r for r in self._rows(True) if r["source"] == source and str(r["id"]) == str(id)), None)
        if current is None:
            raise NotFound(f"no {source} job {id}")
        if current["status"] in ACTIVE:
            raise Conflict("A job that is still running cannot be removed.", "Cancel it first.")
        self._mark([current["key"]])
        return current

    def clear_finished(self, source: str = "") -> int:
        """Remove every finished job (optionally of one source) from the history; active jobs stay. Returns how many."""
        keys = [r["key"] for r in self._rows() if r["status"] in TERMINAL and (not source or r["source"] == source)]
        self._mark(keys)
        return len(keys)

    def _mark(self, keys: list[str]) -> None:
        now = self.clock().isoformat()
        if self._store is None:
            self._dismissed.update(keys)
            return
        with self._store.conn:
            self._store.conn.executemany("insert or replace into work_dismissed(key, at) values(?, ?)", [(k, now) for k in keys])

    async def pause(self, source: str, id) -> dict:
        """Ask a running job to stop after its current unit of work, keeping everything done so far (it can then be resumed)."""
        current = self.get(source, id)
        if current is None:
            raise NotFound(f"no {source} job {id}")
        pauser = self._pause.get(source)
        if pauser is None or not current.get("pause"):
            raise Conflict("This job cannot be paused.", f"It is {current['status']}.")
        return await xcall(pauser, str(id))

    async def resume(self, source: str, id) -> dict:
        current = self.get(source, id)
        if current is None:
            raise NotFound(f"no {source} job {id}")
        resumer = self._resume.get(source)
        if resumer is None or not current.get("resume"):
            raise Conflict("This job cannot be resumed.", f"It is {current['status']}.")
        return await xcall(resumer, str(id))

    def snapshot(self) -> list[dict]:
        now = self.clock()
        keep = []
        for r in self._rows():
            if r["status"] in ACTIVE:
                keep.append(r)
                continue
            fin = _parse(r.get("finished"))
            if fin is not None and (now - fin).total_seconds() <= self.recent:
                keep.append(r)
        keep.sort(key=lambda r: (r["status"] not in ACTIVE, -(_parse(r.get("started")) or datetime.datetime.min.replace(tzinfo=datetime.UTC)).timestamp()))
        return keep[:MAX_ROWS]

    def get(self, source: str, id) -> dict | None:
        return next((r for r in self._rows() if r["source"] == source and str(r["id"]) == str(id)), None)

    def find_job(self, qid: str) -> dict | None:
        """One job by its exact id or `source:id` key, or by an unambiguous prefix of at least 6 characters; never a loose substring."""
        target = (qid or "").strip().lower()
        if not target:
            return None
        rows = self._rows()
        for r in rows:
            if target in (str(r["id"]).lower(), str(r.get("key", "")).lower(), f"{r['source']}_{str(r['id']).lower()}"):
                return r
        if len(target) >= 6:
            hits = [r for r in rows if str(r["id"]).lower().startswith(target)]
            if len(hits) == 1:
                return hits[0]
        return None

    def active_for_session(self, sid: str) -> bool:
        return any(r["session"] == sid and r["status"] in ACTIVE for r in self._rows())

    async def cancel(self, source: str, id) -> dict:
        if source not in self._sources:
            raise NotFound(f"unknown work source {source!r}")
        current = self.get(source, id)
        if current is None:
            raise NotFound(f"no {source} job {id}")
        if not current["cancel"]:
            raise Conflict(f"this job is already {current['status']}" if current["status"] in TERMINAL else "this job cannot be cancelled")
        canceller = self._sources[source][1]
        if canceller is None:
            raise Conflict("this job cannot be cancelled")
        return await xcall(canceller, str(id))


def build_work(svc) -> WorkBoard:
    """Composition (services.py): every job source that exists in this app. Providers look the service up when called, so build order does not matter."""
    board = WorkBoard(store=svc.st, ledger=getattr(svc, "ledger", None))
    st = svc.st

    async def cancel_run(rid: str):
        kind = st.conn.execute("select kind from agent_run where id=?", (rid,)).fetchone()
        owner = {"browser": getattr(getattr(svc, "browser", None), "runs", None), "desktop": getattr(svc, "desktop_runs", None)}.get(
            kind["kind"] if kind else ""
        )
        if owner is not None:
            return await xcall(owner.cancel, rid)
        from .runs import RunStore  # noqa: PLC0415

        return await xcall(RunStore(st, bus=getattr(svc, "bus", None)).cancel, rid)

    async def cancel_task(tid: str):
        from .states import Status  # noqa: PLC0415

        t = await st.a.get_task(int(tid))
        if t is None:
            raise NotFound("task not found")
        if Status(t["status"]) == Status.Queued:
            await st.a.transition(int(tid), "Planning")
        await st.a.transition(int(tid), "Failed")
        await st.a.set_result(int(tid), "Cancelled by you.")
        return await st.a.get_task(int(tid))

    board.register("runs", lambda: run_rows(st), cancel_run)
    board.register("tasks", lambda: task_rows(st), cancel_task)
    if getattr(svc, "delegate", None) is not None:
        board.register("delegate", lambda: delegate_rows(svc.delegate), svc.delegate.cancel)
    if getattr(svc, "stocks", None) is not None:
        board.register("stocks", lambda: stock_rows(svc.stocks), svc.stocks.cancel)
    if getattr(svc, "study", None) is not None:
        board.register("study", lambda: study_rows(svc.study), svc.study.cancel, svc.study.resume)

    async def cancel_blog(bid: str):
        blogs = getattr(svc, "blog", None)
        if blogs is None:
            raise Conflict("this job cannot be cancelled")
        return await blogs.cancel(bid)

    async def resume_blog(bid: str):
        blogs = getattr(svc, "blog", None)
        if blogs is None:
            raise Conflict("this job cannot be resumed")
        return await blogs.resume(bid)

    async def cancel_research(rid: str):
        return await svc.research.cancel(rid)

    async def resume_research(rid: str):
        service = svc.research
        return await (service.approve(rid) if service.get(rid)["status"] == "awaiting_plan" else service.resume(rid))

    async def pause_research(rid: str):
        return await svc.research.pause(rid)

    if getattr(svc, "research", None) is not None:
        board.register("research", lambda: research_rows(svc.research), cancel_research, resume_research, pause_research)
    if getattr(svc, "build", None) is not None:
        board.register("build", lambda: build_rows(svc.build), *build_work_controls(svc.build))
    if getattr(svc, "skillstudio", None) is not None:
        async def cancel_skill(jid: str):
            if not svc.skillstudio.cancel(jid):
                raise Conflict("this job is not running")
            return {"status": "cancelled"}
        board.register("skill", lambda: skill_rows(svc.skillstudio), cancel_skill)
    async def cancel_team(rid: str):
        teams = getattr(svc, "teams", None)
        if teams is None or not await teams.cancel(rid.split(":", 1)[0]):
            raise Conflict("this team is not running")
        return {"status": "cancelled"}
    board.register("teams", lambda: team_rows(svc.teams.store) if getattr(svc, "teams", None) is not None else [], cancel_team)   # PTM-22: looked up when called
    board.register("blog", lambda: blog_rows(svc.blog) if getattr(svc, "blog", None) is not None else [], cancel_blog, resume_blog)

    def _mailsync():
        return getattr(getattr(svc, "google", None), "mailsync", None)

    async def cancel_mail(aid: str):
        ms = _mailsync()
        if ms is None:
            raise Conflict("this job cannot be cancelled")
        ms.cancel(aid)
        return {"status": "cancelled"}

    board.register("mail", lambda: mail_rows(_mailsync()) if _mailsync() is not None else [], cancel_mail)
    return board


def make_work_api(board: WorkBoard) -> APIRouter:
    r = APIRouter(prefix="/api/work")

    @r.get("")
    async def work():
        return {"work": await aio.run_blocking(board.snapshot)}

    @r.get("/history")
    async def history(status: str = "", source: str = "", limit: int = HISTORY_LIMIT):
        return {"work": await aio.run_blocking(board.history, status, source, limit)}

    @r.post("/clear")
    async def clear(source: str = ""):
        return {"cleared": await aio.run_blocking(board.clear_finished, source)}

    @r.get("/{source}/{wid}")
    async def one(source: str, wid: str):
        w = await aio.run_blocking(board.get, source, wid)
        if w is None:
            raise NotFound(f"no {source} job {wid}")
        return w

    @r.post("/{source}/{wid}/cancel")
    async def cancel(source: str, wid: str):
        await board.cancel(source, wid)
        return await aio.run_blocking(board.get, source, wid)

    @r.post("/{source}/{wid}/pause")
    async def pause(source: str, wid: str):
        await board.pause(source, wid)
        return await aio.run_blocking(board.get, source, wid)

    @r.post("/{source}/{wid}/resume")
    async def resume(source: str, wid: str):
        await board.resume(source, wid)
        return await aio.run_blocking(board.get, source, wid)

    @r.delete("/{source}/{wid}")
    async def remove(source: str, wid: str):
        await aio.run_blocking(board.dismiss, source, wid)
        return {"removed": f"{source}:{wid}"}

    return r
