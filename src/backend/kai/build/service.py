"""Build job: BMAD phases as a durable background job with human gates (SPEC-build BD-1..BD-7 / PBD-03).

bootstrap -> brief -> prd -> [ux] -> architecture -> stories -> build -> deliver, one `claude -p` run per phase (the `runner`),
build = one `bmad-build-auto` run per story. After a gated phase the job waits as `awaiting_approval`: `approve` goes on,
`request_changes` reruns that phase with the reviewer's comment. A story that comes back `blocked` stops the job as `blocked`
with its reason (retries, the stall rule and the per-job money caps are PBD-04). A restart marks unfinished jobs `interrupted`
and `resume` continues from the first phase not yet done, so finished phases are never paid for twice.

Everything that touches the outside is injected (`runner`, `board`, `mark`, `bootstrap`, `vcs`) so the machine is tested with fakes."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import aio
from .. import log as _log
from ..errors import Conflict, Validation
from ..xcall import xcall
from . import bootstrap as bs
from . import deliver as dv
from . import prompts, standards
from .store import ACTIVE, STOPPED, WAITING, BuildStore
from .tickets import mark as ticket_mark
from .tickets import read_board

log = logging.getLogger("kai.build.service")

FEATURE = "build"
BUDGET_KEY, BUDGET_DEFAULT, BUDGET_HARD = "build.budget_usd", 10.0, 30.0
RUN_KEY, RUN_DEFAULT = "build.run_usd", 2.0
WALL_KEY, WALL_DEFAULT = "build.wall_minutes", 240.0
MAX_STANDARDS_ROUNDS = 2                          # BD-S3 fix runs for standards findings before they are left for the reviewer
MAX_REVISIONS, MAX_ATTEMPTS = 3, 3                # BD-L1 revisions per planning phase, BD-L2 attempts per story
GATES_KEY = "build.gates"
REVISIONS = ".revisions"                         # _bmad-output/.revisions/<phase>-<n>/...: documents as they were before a rewrite
ALL_GATES = ("prd", "architecture", "stories", "epic")
DEFAULT_GATES = ALL_GATES
GATE_AFTER = {"prd": "prd", "architecture": "architecture", "stories": "stories", "epic": "verify"}     # gate name -> phase it follows
RUN_PHASES = ("bootstrap", "brief", "prd", "ux", "architecture", "stories", "build", "verify", "deliver")
PLANNING = ("brief", "prd", "ux", "architecture", "stories")
UI_WORDS = re.compile(r"\b(web ?app|website|web site|page|dashboard|ui|ux|screen|mobile|android|ios|react|frontend|front-end|app)\b", re.I)


@dataclass
class RunResult:
    ok: bool
    cost: float = 0.0
    text: str = ""
    session_id: str = ""
    error: str = ""


class _Paused(Exception):
    """A pause was requested and the current run is done."""


class _Stop(Exception):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


Runner = Callable[..., Awaitable[RunResult]]


class BuildService:
    def __init__(self, store, runner: Runner, *, board=read_board, mark=ticket_mark, bootstrap=None, vcs=None, bus=None, check_workspace=None, preflight=None):
        self.st = store
        self.store = BuildStore(store)
        self.runner, self.board, self.mark, self.bus = runner, board, mark, bus
        self.check_workspace = check_workspace          # path -> real path; raises when outside the allowed folders
        self.preflight = preflight                      # () -> list of what is missing on this PC (node, uv, claude ...)
        self.bootstrap = bootstrap or self._real_bootstrap
        self.vcs = vcs or _Git()
        self.on_finish = None            # set by the web app: tell the chat that asked
        self.on_start = None
        self._tasks: dict[str, asyncio.Task] = {}
        self._pause: set[str] = set()
        self.store.mark_interrupted()

    @staticmethod
    async def _real_bootstrap(ws, *, runner):
        await bs.bootstrap_workspace(ws, runner=runner)

    # ---- reading ---------------------------------------------------------------------------------------------------
    def get(self, jid: str) -> dict[str, Any]:
        return self.store.get_job(jid)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.store.list_jobs(limit)

    async def board_of(self, jid: str) -> dict[str, Any]:
        return await self.board(self.store.get_job(jid)["workspace"])

    def _budget(self) -> float:
        try:
            v = float(self.st.get_setting(BUDGET_KEY, BUDGET_DEFAULT))
        except (TypeError, ValueError):
            return BUDGET_DEFAULT
        return min(max(v, 0.0), BUDGET_HARD)

    def _run_budget(self) -> float:
        try:
            return max(0.1, float(self.st.get_setting(RUN_KEY, RUN_DEFAULT)))
        except (TypeError, ValueError):
            return RUN_DEFAULT

    def _wall_minutes(self) -> float:
        try:
            return max(0.0, float(self.st.get_setting(WALL_KEY, WALL_DEFAULT)))
        except (TypeError, ValueError):
            return WALL_DEFAULT

    def get_settings(self) -> dict[str, Any]:
        return {"budget_usd": self._budget(), "budget_max_usd": BUDGET_HARD, "run_usd": self._run_budget(), "wall_minutes": self._wall_minutes(),
                "gates": list(self.gates()), "all_gates": list(ALL_GATES)}

    def set_settings(self, budget_usd: float | None = None, run_usd: float | None = None, wall_minutes: float | None = None,
                     gates: list[str] | None = None) -> dict[str, Any]:
        if budget_usd is not None:
            if not 0.5 <= budget_usd <= BUDGET_HARD:
                raise Validation(f"The build budget must be between 0.5 and {BUDGET_HARD:g} USD.")
            self.st.set_setting(BUDGET_KEY, round(float(budget_usd), 2))
        if run_usd is not None:
            if not 0.1 <= run_usd <= 10:
                raise Validation("The budget of one run must be between 0.1 and 10 USD.")
            self.st.set_setting(RUN_KEY, round(float(run_usd), 2))
        if wall_minutes is not None:
            if not 1 <= wall_minutes <= 1440:
                raise Validation("The time limit must be between 1 and 1440 minutes.")
            self.st.set_setting(WALL_KEY, float(wall_minutes))
        if gates is not None:
            self.set_gates(gates)
        return self.get_settings()

    def gates(self) -> tuple[str, ...]:
        raw = self.st.get_setting(GATES_KEY, None)
        if raw is None:
            return DEFAULT_GATES
        items = raw if isinstance(raw, (list, tuple)) else str(raw).replace(",", " ").split()
        return tuple(g for g in ALL_GATES if g in items)

    def set_gates(self, gates: list[str]) -> tuple[str, ...]:
        bad = [g for g in gates if g not in ALL_GATES]
        if bad:
            raise Validation(f"Unknown gate: {bad[0]}. Use any of: {', '.join(ALL_GATES)}.")
        self.st.set_setting(GATES_KEY, [g for g in ALL_GATES if g in gates])
        return self.gates()

    # ---- lifecycle -------------------------------------------------------------------------------------------------
    async def start(self, idea: str, workspace: str, session: str = "", title: str = "") -> str:
        idea = " ".join(str(idea or "").split())
        if len(idea) < 4:
            raise Validation("Say what to build.")
        if not workspace:
            raise Validation("Pick a folder for the project.")
        if self.preflight is not None and (missing := self.preflight()):
            raise Conflict(f"Building needs {', '.join(missing)} on this PC.", "Install it and try again.")
        if self.check_workspace is not None:
            workspace = self.check_workspace(workspace)
        jid = self.store.create_job(idea, workspace=str(workspace), session=session, title=title)
        self.store.update_job(jid, flags={"gates": list(self.gates()), "ux": bool(UI_WORDS.search(idea)), "done": [], "feedback": {}})
        self._launch(jid)
        return jid

    def _launch(self, jid: str) -> None:
        self._pause.discard(jid)
        self._tasks[jid] = asyncio.get_running_loop().create_task(self._in_turn(jid, self._run(jid)))

    def _alive(self, jid: str) -> bool:
        t = self._tasks.get(jid)
        return t is not None and not t.done()

    async def wait(self, jid: str) -> dict[str, Any]:
        task = self._tasks.get(jid)
        if task:
            await asyncio.gather(task, return_exceptions=True)
        return self.store.get_job(jid)

    async def pause(self, jid: str) -> dict[str, Any]:
        j = self.store.get_job(jid)
        if j["status"] in WAITING:
            return j
        if j["status"] not in ACTIVE or not self._alive(jid):
            raise Conflict("Only a running build can be paused.", f"This one is {j['status']}.")
        self._pause.add(jid)
        self.store.set_step(jid, "Pausing after the current step")
        self._publish(jid, j["status"], "Pausing after the current step")
        return self.store.get_job(jid)

    async def resume(self, jid: str) -> dict[str, Any]:
        j = self.store.get_job(jid)
        if j["status"] not in STOPPED:
            raise Conflict("Only a paused or stopped build can be resumed.", f"This one is {j['status']}.")
        if j["status"] == "awaiting_approval":
            raise Conflict("This build is waiting for your approval.", "Approve it or request changes.")
        if self._alive(jid):
            raise Conflict("This build is still finishing its current step.", "Try again in a moment.")
        await self._fresh_story(jid, j)
        self.store.reopen(jid)
        self._publish(jid, "running", "Waiting to start")
        self._launch(jid)
        return self.store.get_job(jid)

    async def _fresh_story(self, jid: str, j: dict[str, Any]) -> None:
        """A person resumed after a story stopped the build: that story gets a fresh set of attempts and is reopened."""
        ref = j["flags"].get("stopped_story", "")
        if not ref:
            return
        board = await self.board(j["workspace"])
        if any(c["ref"] == ref for c in self._cards(board, "blocked")):
            await self.mark(j["workspace"], ref, "draft")
        self.store.reset_counter(jid, f"story:{ref}")
        self.store.clear_attempts(jid, ref)
        self.store.set_flags(jid, stopped_story="")

    async def approve(self, jid: str) -> dict[str, Any]:
        j = self._gated(jid)
        gate = j["flags"].get("gate", "")
        if gate == "epic":                                   # acceptance: only a human (or this approval) marks stories done
            ws = j["workspace"]
            for card in self._cards(await self.board(ws), "review"):
                await self.mark(ws, card["ref"], "done")
        self.store.set_flags(jid, gate="")
        self.store.reopen(jid)
        self._publish(jid, "running", "Continuing")
        self._launch(jid)
        return self.store.get_job(jid)

    async def request_changes(self, jid: str, comment: str) -> dict[str, Any]:
        j = self._gated(jid)
        comment = " ".join(str(comment or "").split())
        if not comment:
            raise Validation("Say what should change.")
        gate = j["flags"].get("gate", "")
        phase = GATE_AFTER[gate]
        if self.store.count(jid, f"rev:{phase}") >= MAX_REVISIONS:
            raise Conflict(f"You have used all {MAX_REVISIONS} revisions of the {phase}.", "Approve it as it is, fix it by hand, or stop the build.")
        flags = j["flags"]
        flags["done"] = [p for p in flags.get("done", []) if p != phase]
        flags["feedback"] = {**flags.get("feedback", {}), phase: comment}
        flags["gate"] = ""
        self.store.update_job(jid, flags=flags)
        n = self.store.bump(jid, f"rev:{phase}")
        await aio.run_blocking(snapshot, j["workspace"], f"{phase}-{n}")
        self.store.reopen(jid)
        self._publish(jid, "running", f"Revising the {phase}")
        self._launch(jid)
        return self.store.get_job(jid)

    async def cancel(self, jid: str) -> dict[str, Any]:
        j = self.store.get_job(jid)
        if j["status"] not in (*ACTIVE, *WAITING):
            return j
        task = self._tasks.get(jid)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self.store.get_job(jid)["status"] in (*ACTIVE, *WAITING):
            self.store.set_step(jid, "Cancelled")
            self.store.move(jid, "cancelled")
        self._pause.discard(jid)
        self._publish(jid, "cancelled", "Cancelled")
        return self.store.get_job(jid)

    def _gated(self, jid: str) -> dict[str, Any]:
        j = self.store.get_job(jid)
        if j["status"] != "awaiting_approval":
            raise Conflict("This build is not waiting for approval.", f"It is {j['status']}.")
        return j

    # ---- plumbing --------------------------------------------------------------------------------------------------
    @staticmethod
    async def _in_turn(jid: str, coro):
        token = _log.set_turn(f"run-build-{jid}")
        try:
            return await coro
        finally:
            _log.reset_turn(token)

    def _publish(self, jid: str, status: str, step: str) -> None:
        if self.bus is not None:
            with contextlib.suppress(Exception):
                self.bus.publish("build_progress", {"id": jid, "status": status, "step": step})

    async def _notify(self, jid: str) -> None:
        j = self.store.get_job(jid)
        if j["status"] in ("cancelled", "paused") or self.on_finish is None:
            return
        try:
            await xcall(self.on_finish, j)
        except Exception as e:  # noqa: BLE001
            log.warning("on_finish failed for build %s: %s", jid, e)

    def _checkpoint(self, jid: str) -> None:
        if jid in self._pause:
            self._pause.discard(jid)
            self.store.set_step(jid, "Paused")
            self.store.move(jid, "paused")
            self._publish(jid, "paused", "Paused")
            raise _Paused

    def _stage(self, jid: str, phase: str, step: str) -> None:
        self.store.move(jid, "running")
        self.store.set_phase(jid, phase, step)
        self._publish(jid, "running", step)

    def _check_budget(self, jid: str) -> float:
        """Money left for the next run; stops the job when the per-job cap is used up."""
        j = self.store.get_job(jid)
        wall = self._wall_minutes()
        if wall and j["flags"].get("active_s", 0.0) >= wall * 60:
            raise _Stop("blocked", f"The build reached its time limit of {wall:g} minutes of work. Raise it in settings to continue.")
        left = self._budget() - j["cost"]
        if left <= 0.01:
            raise _Stop("blocked", f"The build budget of {self._budget():g} USD is used up. Raise it in settings to continue.")
        return min(self._run_budget(), left)

    @staticmethod
    def _cards(board: dict, column: str) -> list[dict]:
        return next((c["cards"] for c in board["columns"] if c["id"] == column), [])

    async def _agent(self, jid: str, phase: str, prompt: str) -> RunResult:
        budget = self._check_budget(jid)
        j = self.store.get_job(jid)
        t0 = time.monotonic()
        try:
            res = await self.runner(prompt, phase=phase, cwd=j["workspace"], budget_usd=budget, job_id=jid, session_id=j["flags"].get("session_id", ""))
        finally:
            self.store.set_flags(jid, active_s=round(self.store.get_job(jid)["flags"].get("active_s", 0.0) + time.monotonic() - t0, 3))
        if res.cost:
            self.store.add_cost(jid, res.cost)
        if not res.ok:
            raise _Stop("failed", res.error or f"The {phase} run failed.")
        return res

    # ---- pipeline --------------------------------------------------------------------------------------------------
    def _next_phase(self, j: dict[str, Any]) -> str | None:
        done = set(j["flags"].get("done", []))
        for p in RUN_PHASES:
            if p in done or (p == "ux" and not j["flags"].get("ux")):
                continue
            return p
        return None

    def _mark_done(self, jid: str, phase: str) -> None:
        done = self.store.get_job(jid)["flags"].get("done", [])
        self.store.set_flags(jid, done=[*done, phase])

    async def _run(self, jid: str) -> None:
        try:
            while True:
                self._checkpoint(jid)
                j = self.store.get_job(jid)
                phase = self._next_phase(j)
                if phase is None:
                    break
                await self._phase(jid, phase)
                self._mark_done(jid, phase)
                gate = next((g for g, p in GATE_AFTER.items() if p == phase and g in j["flags"].get("gates", [])), "")
                if gate:
                    self.store.set_flags(jid, gate=gate)
                    self.store.set_step(jid, f"Waiting for your approval of the {gate}")
                    self.store.move(jid, "awaiting_approval")
                    self._publish(jid, "awaiting_approval", f"Waiting for your approval of the {gate}")
                    await self._notify(jid)
                    return
            self.store.set_step(jid, "Delivered")
            self.store.move(jid, "done")
            self._publish(jid, "done", "Delivered")
            await self._notify(jid)
        except _Paused:
            return
        except _Stop as s:
            self._stop(jid, s.status, s.reason)
            await self._notify(jid)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - a job never dies silently
            log.exception("build %s crashed", jid)
            self._stop(jid, "failed", f"{type(e).__name__}: {e}"[:300])
            await self._notify(jid)

    def _stop(self, jid: str, status: str, reason: str) -> None:
        with contextlib.suppress(Exception):
            self.store.set_step(jid, "Stopped")
            self.store.move(jid, status, error=reason)
        self._publish(jid, status, reason)

    async def _phase(self, jid: str, phase: str) -> None:
        j = self.store.get_job(jid)
        ws = j["workspace"]
        if phase == "bootstrap":
            self._stage(jid, phase, "Setting up the project")
            await self.bootstrap(ws, runner=self._setup_runner(jid))
        elif phase in PLANNING:
            self._stage(jid, phase, f"Writing the {phase}")
            await self._agent(jid, phase, prompts.render(phase, idea=j["idea"], feedback=j["flags"].get("feedback", {}).get(phase, "")))
            if phase == "stories":
                await self._after_stories(jid, ws)
        elif phase == "build":
            await self._build(jid, ws)
        elif phase == "verify":
            await self._verify(jid, ws)
        elif phase == "deliver":
            await self._deliver(jid, ws)

    async def _deliver(self, jid: str, ws: str) -> None:
        """No model run: write the hand-over document and commit it. Nothing is pushed here (BD-7)."""
        self._stage(jid, "deliver", "Writing the hand-over")
        board = await self.board(ws)
        branch = await self.vcs.branch(ws)
        hints = dv.run_hints(ws)
        text = dv.render(self.store.get_job(jid), board, branch, hints, dv.list_docs(ws))
        await aio.run_blocking(_write_doc, ws, dv.DELIVERY, text)
        await self.vcs.commit_all(ws, "Hand-over: delivery summary")
        self.store.set_flags(jid, summary={"stories": board["total"], "done": board["done"], "progress": board["progress"],
                                           "branch": branch, "run": hints, "doc": dv.DELIVERY})

    async def push(self, jid: str, remote: str, *, confirm: bool = False) -> dict[str, Any]:
        """The only way anything leaves this machine: a finished build, a named remote, and an explicit confirmation."""
        j = self.store.get_job(jid)
        if j["status"] != "done":
            raise Conflict("Only a finished build can be pushed.", f"This one is {j['status']}.")
        if not confirm:
            raise Validation("Please confirm the push.", "Pushing publishes the branch to the remote you name.")
        remote = (remote or "").strip()
        if not dv.REMOTE_OK.match(remote):
            raise Validation("That is not a usable remote name or address.", "Use a remote such as origin, or a git URL.")
        branch = j["flags"].get("summary", {}).get("branch") or await self.vcs.branch(j["workspace"])
        if not branch:
            raise Conflict("The build has no branch to push.")
        await self.vcs.push(j["workspace"], remote, branch)
        self.store.set_flags(jid, pushed={"remote": remote, "branch": branch})
        return self.store.get_job(jid)

    async def _verify(self, jid: str, ws: str) -> None:
        """Code review, e2e tests and a retrospective for the epic; after a reviewer's changes a fix run comes first (BD-5)."""
        feedback = self.store.get_job(jid)["flags"].get("feedback", {}).get("verify", "")
        await self._standards(jid, ws)
        steps = [("fix", "Applying your changes")] if feedback else []
        steps += [("review", "Reviewing the code"), ("tests", "Writing and running the e2e tests"), ("retro", "Writing the retrospective")]
        for name, step in steps:
            self._checkpoint(jid)
            self._stage(jid, "verify", step)
            await self._agent(jid, name, prompts.render(name, feedback=feedback))
        await self._standards(jid, ws, fix=False)
        await self.vcs.commit_all(ws, "Verification: code review, e2e tests, retrospective")

    async def _standards(self, jid: str, ws: str, *, fix: bool = True) -> None:
        """Check the engineering standards; send up to MAX_STANDARDS_ROUNDS fix runs for what is wrong, then write the report (BD-S3)."""
        rounds = 0
        found = await aio.run_blocking(standards.check, ws)
        while fix and found and rounds < MAX_STANDARDS_ROUNDS:
            self._checkpoint(jid)
            rounds += 1
            self._stage(jid, "verify", f"Fixing {len(found)} standards finding(s) (round {rounds})")
            await self._agent(jid, "standards", prompts.render("standards", findings=standards.findings_text(found)))
            found = await aio.run_blocking(standards.check, ws)
        if fix:
            self.store.set_flags(jid, standards={"open": len(found), "rounds": rounds})
        else:
            self.store.set_flags(jid, standards={**self.store.get_job(jid)["flags"].get("standards", {"rounds": 0}), "open": len(found)})
        await aio.run_blocking(_write_doc, ws, "_bmad-output/verification/standards.md", standards.render_report(found))

    def _setup_runner(self, jid: str):
        async def run(prompt, *, phase="setup", cwd=""):
            return await self._agent(jid, "bootstrap", prompt)
        return run

    async def _after_stories(self, jid: str, ws: str) -> None:
        board = await self.board(ws)
        if not board["total"]:
            raise _Stop("blocked", "The story breakdown produced no stories. Request changes or stop.")
        if board["problems"]:
            raise _Stop("blocked", f"The ticket tree has problems: {board['problems'][0]}")
        for card in self._cards(board, "backlog"):         # planning leaves stub plans marked ready-for-dev; build-auto refuses those
            await self.mark(ws, card["ref"], "draft")
        await self.vcs.commit_all(ws, "BMAD planning artifacts")

    async def _build(self, jid: str, ws: str) -> None:
        board = await self.board(ws)
        epics = sorted({c["epic"] for col in board["columns"] for c in col["cards"] if c["epic"]})
        if epics:
            await self.vcs.ensure_branch(ws, epics[0])
        while True:
            self._checkpoint(jid)
            board = await self.board(ws)
            self.store.set_flags(jid, stories={"done": board["done"], "total": board["total"]})
            if board["blocked"]:
                b = board["blocked"][0]
                self.store.set_flags(jid, stopped_story=b["ref"])
                raise _Stop("blocked", f"Story {b['ref']} is blocked: {b['reason'] or 'no reason given'}")
            pending = [*self._cards(board, "backlog"), *self._cards(board, "in-progress")]
            if not pending:
                return
            ready = [r for r in board["ready"] if any(c["ref"] == r for c in pending)]
            if not ready:
                raise _Stop("blocked", "No story is ready to build: the remaining ones wait on each other.")
            ref = ready[0]
            n = self.store.count(jid, f"story:{ref}") + 1
            self._stage(jid, "build", f"Building story {ref}" + (f", attempt {n}" if n > 1 else "") + f" ({board['done'] + len(self._cards(board, 'review'))} of {board['total']} built)")
            retry = j_flags(self.store, jid).get("retry", {}).get(ref, "")
            res = await self._agent(jid, "build", prompts.render("build", ref=ref, retry=retry))
            self.store.bump(jid, f"story:{ref}")
            after = await self.board(ws)
            col, card = next(((c["id"], k) for c in after["columns"] for k in c["cards"] if k["ref"] == ref), ("", None))
            if col in ("review", "done"):
                self._set_retry(jid, ref, "")
                continue
            status = card["status"] if card else "unknown"
            reason = (card["blocked_reason"] if card else "") or f"it did not finish (status {status})"
            rec = {"n": n, "status": status, "blocked_reason": reason, "diff": await self.vcs.diff_stat(ws), "note": res.text[:300]}
            self.store.record_attempt(jid, ref, rec)
            prev = (self.store.attempts(jid, ref)[:-1] or [None])[-1]
            stalled = prev is not None and (prev["blocked_reason"] == reason or (rec["diff"] and prev["diff"] == rec["diff"]))
            if stalled or n >= MAX_ATTEMPTS:
                self.store.set_flags(jid, stopped_story=ref)
                what = (f"stalled: two attempts in a row ended the same way ({reason})" if stalled
                        else f"is still failing after {n} attempts (last: {reason})")
                raise _Stop("blocked", f"Story {ref} {what}. Fix it by hand or change the story, then resume.")
            if col == "blocked":
                await self.mark(ws, ref, "draft")                 # build-auto halts at once on a blocked plan: reopen it for the retry
            self._set_retry(jid, ref, reason)

    def _set_retry(self, jid: str, ref: str, reason: str) -> None:
        retry = dict(j_flags(self.store, jid).get("retry", {}))
        if reason:
            retry[ref] = reason
        else:
            retry.pop(ref, None)
        self.store.set_flags(jid, retry=retry)


def snapshot(ws: str, name: str) -> None:
    """Copy the project's documents aside before a reviewer's changes rewrite them, so the UI can show what changed (PBD-22)."""
    root = Path(ws) / "_bmad-output"
    if not root.is_dir():
        return
    dest = root / REVISIONS / name
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if p.is_file() and p.suffix in (".md", ".toml") and not any(x.startswith(".") for x in rel.parts):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest / rel)


def _write_doc(ws: str, rel: str, text: str) -> None:
    """Write a document into the project; a workspace that does not exist (a fake one in tests) is left alone."""
    root = Path(ws)
    if root.is_dir():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf8")


def j_flags(store, jid: str) -> dict[str, Any]:
    return store.get_job(jid)["flags"]


class _Git:
    """Default version control: the real git helpers from bootstrap.py."""
    async def commit_all(self, ws, message):
        return await bs.commit_all(ws, message)

    async def ensure_branch(self, ws, name):
        await bs.ensure_branch(ws, name)

    async def diff_stat(self, ws):
        return await bs.diff_signature(ws)

    async def branch(self, ws):
        return await bs.current_branch(ws)

    async def push(self, ws, remote, branch):
        return await bs.push_branch(ws, remote, branch)

