"""PSK-18: Skill Studio, the one place that runs the whole flow: need check -> draft -> lint -> review -> routing -> dry-run trial ->
write as a draft with its verification -> the user's approval -> live. Also change (staged beside the live version), delete (to the trash)
and restore. Every run is a job on the work board (step, elapsed, cancel).

Nothing here is a side door: model calls go through the injected gateway `ask` (Claude only, PSK-10), the trial runs through the
AgentLoop/Executor under the dry-run policy, and going live is the existing `Approvals` gate plus the hash-bound verification."""
import asyncio
import datetime
import difflib
import time
from dataclasses import dataclass, field

from ..approvals import Approvals
from ..errors import ProviderDown
from ..onebrain.catalog import Catalog
from ..skills import SkillError, SkillLibrary
from ..studio_common import job_context
from . import verify
from .author import Draft
from .lint import lint
from .need import Need, check_need
from .review import author_with_review
from .routing_check import check_routing
from .trial import TrialResult, run_trial

BUILTIN_SOURCES = frozenset({"hand"})   # shipped skills: they cannot be deleted
ROUTING_FIX_ROUNDS = 2                  # more author rounds when the routing test fails (a live run needed more than one)


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat()


@dataclass
class Outcome:
    kind: str    # need | drafted | staged | refused | invalid | tried | approved | discarded | deleted | restored | confirm | error
    message: str = ""
    name: str = ""
    passed: bool = False
    need: Need | None = None
    report: dict | None = None
    text: str = ""
    diff: str = ""
    trial: TrialResult | None = None
    issues: str = ""
    extra: dict = field(default_factory=dict)


class SkillStudio:
    KIND, NOUN = "skill", "skill"   # approval kind (`<kind>` / `<kind>_edit`) and the word used for audit rows and the work board; Agent Studio overrides both

    def __init__(self, lib: SkillLibrary, ask, catalog_fn, runner, store, *, audit=None, sandbox=None, embed=None, clock=time.monotonic):
        """`catalog_fn()` -> a fresh Catalog (real tools + current skills); `runner` -> trial.make_loop_runner(...); `sandbox(code)` -> a dict."""
        self.lib, self.ask, self.catalog_fn, self.runner = lib, ask, catalog_fn, runner
        self.store, self.audit, self.sandbox, self.embed, self.clock = store, audit, sandbox, embed, clock
        self.approvals = self._make_approvals(store, lib)
        self.jobs: dict[str, dict] = {}
        self.team_names = lambda: None   # PTM-54: set by teams.wire to the playbook names; None = do not check a skill's `team:`

    def _make_approvals(self, store, lib) -> Approvals:
        return Approvals(store, lib)

    # ------------------------------------------------------------------ jobs (work board)
    def _job(self, title: str, kind: str):
        return job_context(self.jobs, title, kind, prefix=self.NOUN, clock=self.clock)

    def cancel(self, jid: str) -> bool:
        t = (self.jobs.get(jid) or {}).get("task")
        if t is not None:
            t.cancel()
            return True
        return False

    def _record(self, action: str, name: str, **meta) -> None:
        if self.audit is not None:
            self.audit.record("user", f"{self.NOUN}.{action}", name, meta=meta)

    # ------------------------------------------------------------------ helpers
    def _existing(self) -> dict[str, str]:
        return {s["name"]: s.get("description", "") for s in self.lib.all_skills()}

    def _refused(self, e: ProviderDown) -> Outcome:
        return Outcome("refused", f"Skill authoring needs Claude and it is not available right now: {e.message if hasattr(e, 'message') else e}", issues=str(e))

    def _sandbox(self, code: str) -> dict:
        if self.sandbox is None:
            return {"ok": False, "reason": "unverified", "error": "sandbox offline: the code was not run", "sandbox": False}
        return self.sandbox(code)

    async def _verify(self, job, draft: Draft, res, catalog: Catalog, name_for_extra: str = "", extra_probes=None):
        job["set"]("checking that it is picked for the right requests")
        routing = check_routing(draft, catalog, self.embed, extra_probes=extra_probes)
        job["set"]("trial run (nothing is sent or changed)")
        if res.lint.ok and routing.ok and res.review is not None and res.review.passed:
            trial = await run_trial(draft, self.runner, self.ask, max_risk=res.lint.max_risk, sandbox=self._sandbox)
        else:
            trial = TrialResult(status="skipped", error="not run: an earlier check did not pass")
        return routing, trial

    async def _build(self, job, request: str, catalog: Catalog, *, current: str = "", change: str = "", name: str = "", existing=None):
        """author + lint + review loop, then the routing test (one more author round on a routing failure), then the trial."""
        job["set"]("asking Claude to write it")
        res = await author_with_review(self.ask, request, catalog, existing=existing or {}, current=current, change=change, name=name, teams=self.team_names())
        routing, trial = await self._verify(job, res.draft, res, catalog)
        for _ in range(ROUTING_FIX_ROUNDS):
            if routing.ok or not res.lint.ok:
                break
            job["set"]("fixing how it is picked")
            res = await author_with_review(self.ask, request, catalog, existing=existing or {}, current=res.draft.to_skill_md(),
                                           change="fix the routing problems listed below; keep everything else", name=res.draft.name,
                                           notes=routing.notes(), teams=self.team_names())
            routing, trial = await self._verify(job, res.draft, res, catalog)
        return res, routing, trial

    @staticmethod
    def _issues(res, routing, trial) -> str:
        return "\n".join(x for x in (res.issues(), routing.notes(), trial.notes()) if x)

    def _queue_approval(self, kind: str, name: str) -> None:
        with self.store.conn:
            self.store.conn.execute("update approval set status='superseded' where kind=? and ref=? and status='pending'", (kind, name))
            self.store.conn.execute("insert into approval(kind,ref,status) values(?,?, 'pending')", (kind, name))

    def _pending_id(self, kind: str, name: str) -> int | None:
        row = self.store.conn.execute("select id from approval where kind=? and ref=? and status='pending' order by id desc", (kind, name)).fetchone()
        return row["id"] if row else None

    # ------------------------------------------------------------------ create
    async def create(self, request: str, *, force: bool = False) -> Outcome:
        async with self._job(f"Skill: {request.strip()[:60]}", "create") as job:
            catalog = self.catalog_fn()
            if not force:
                need = check_need(request, catalog, self.embed)
                if need.verdict != "new":
                    return Outcome("need", need.message, name=need.capability.split(":", 1)[-1] if need.capability else "", need=need)
            try:
                res, routing, trial = await self._build(job, request, catalog, existing=self._existing())
            except ProviderDown as e:
                return self._refused(e)
            draft, text = res.draft, res.draft.to_skill_md()
            report = verify.build_report(text, res.lint, res.review, routing, trial, rounds=res.rounds)
            issues = self._issues(res, routing, trial)
            if any(f.code.startswith("NAME_") for f in res.lint.errors):
                return Outcome("invalid", "I could not give the skill a valid name.", name=draft.name, report=report, text=text, issues=issues)
            job["set"]("saving the draft")
            try:
                self.lib.add_skill(draft.name, text, source=verify.STUDIO_SOURCE, created_by="chat", status="draft", kind=draft.kind)
            except SkillError as e:
                return Outcome("invalid", str(e), name=draft.name, report=report, text=text, issues=issues)
            verify.save_report(self.lib, draft.name, report)
            if report["passed"]:
                self._queue_approval(self.KIND, draft.name)
            self._record("create", draft.name, passed=report["passed"], rounds=res.rounds)
            return Outcome("drafted", name=draft.name, passed=report["passed"], report=report, text=text, trial=trial, issues=issues)

    # ------------------------------------------------------------------ change
    async def revise(self, name: str, change: str) -> Outcome:
        current = self.lib.read_skill(name)
        async with self._job(f"Change skill: {name}", "revise") as job:
            catalog = self.catalog_fn()
            existing = self._existing()
            try:
                res, routing, trial = await self._build(job, f"Change the skill `{name}`: {change}", catalog, current=current, change=change, name=name,
                                                        existing=existing)
            except ProviderDown as e:
                return self._refused(e)
            text = res.draft.to_skill_md()
            report = verify.build_report(text, res.lint, res.review, routing, trial, rounds=res.rounds)
            diff = "\n".join(difflib.unified_diff(current.splitlines(), text.splitlines(), "current", "proposed", lineterm=""))
            issues = self._issues(res, routing, trial)
            job["set"]("saving the change beside the live version")
            self.lib.stage(name, text)
            verify.save_report(self.lib, name, report, pending=True)
            if report["passed"]:
                self._queue_approval(f"{self.KIND}_edit", name)
            self._record("revise", name, passed=report["passed"], rounds=res.rounds)
            return Outcome("staged", name=name, passed=report["passed"], report=report, text=text, diff=diff, trial=trial, issues=issues)

    # ------------------------------------------------------------------ try again on the user's own input (still a dry run)
    async def try_run(self, name: str, sample: str) -> Outcome:
        text = self.lib.pending_text(name) or self.lib.read_skill(name)
        async with self._job(f"Try skill: {name}", "try") as job:
            job["set"]("trial run on your request (nothing is sent or changed)")
            catalog = self.catalog_fn()
            from .author import parse_draft_from_text  # noqa: PLC0415 - small helper next to the parser
            draft = parse_draft_from_text(text, name)
            rep = lint(draft, catalog, existing=self._existing(), editing=True, teams=self.team_names())
            trial = await run_trial(draft, self.runner, self.ask, max_risk=rep.max_risk, sandbox=self._sandbox, sample=sample)
            return Outcome("tried", name=name, passed=trial.ok, trial=trial, issues=trial.notes())

    # ------------------------------------------------------------------ review a saved skill (PG-07)
    NEEDS_TESTS = frozenset({"TESTS_MISSING", "SAMPLE_MISSING", "ACCEPTANCE_MISSING", "ACCEPTANCE_BAD", "ACCEPTANCE_TOOL"})   # the file never stores these

    def review_saved(self, name: str) -> dict:
        """The static rules of authoring applied to what is on disk now (the staged change when there is one), plus whether it is still the
        text a person's verification was made for. No model call, nothing changes."""
        from .author import parse_draft_from_text  # noqa: PLC0415
        staged = self.lib.pending_text(name) is not None
        text = self.lib.pending_text(name) or self.lib.read_skill(name)
        rep = lint(parse_draft_from_text(text, name), self.catalog_fn(), existing=self._existing(), editing=True, teams=self.team_names())
        findings = [f for f in rep.findings if f.code not in self.NEEDS_TESTS]
        meta = self.lib._meta(name)   # noqa: SLF001
        verified = verify.check(self.lib, name, pending=staged)[0] if meta.get("source") == verify.STUDIO_SOURCE else None
        return {"name": name, "ok": not any(f.level == "error" for f in findings), "max_risk": rep.max_risk, "verified": verified,
                "findings": [{"level": f.level, "code": f.code, "message": f.message} for f in findings], "status": meta.get("status", ""),
                "version": meta.get("version"), "uses": meta.get("uses", 0), "success_rate": meta.get("success_rate"), "staged": staged}

    # ------------------------------------------------------------------ approve / discard
    async def approve(self, name: str) -> Outcome:
        staged = self.lib.pending_text(name) is not None
        kind = f"{self.KIND}_edit" if staged else self.KIND
        aid = self._pending_id(kind, name)
        if aid is None and not staged and self.lib._meta(name).get("status") == "draft" and self.lib._meta(name).get("source") != verify.STUDIO_SOURCE:
            # a draft Kai learned by itself (or one placed by hand) has no verification and no queued approval: your click is the approval
            self._queue_approval(kind, name)
            aid = self._pending_id(kind, name)
        if aid is None:
            ok, why = verify.check(self.lib, name, pending=staged) if (staged or self.lib._meta(name).get("status") == "draft") else (False, "nothing is waiting for approval")
            return Outcome("error", why or "nothing is waiting for approval", name=name)
        try:
            await asyncio.to_thread(self.approvals.decide, aid, True)
        except (ValueError, SkillError) as e:
            return Outcome("error", str(e), name=name)
        self._record("approve", name, staged=staged)
        meta = self.lib._meta(name)
        return Outcome("approved", f"`{name}` is live (v{meta['version']}). You can use it from the next message.", name=name, passed=True,
                       extra={"version": meta["version"]})

    async def discard(self, name: str) -> Outcome:
        if self.lib.pending_text(name) is not None:
            aid = self._pending_id(f"{self.KIND}_edit", name)
            if aid is not None:
                await asyncio.to_thread(self.approvals.decide, aid, False)
            else:
                self.lib.discard_pending(name)
            self._record("discard", name, staged=True)
            return Outcome("discarded", f"Discarded the proposed change to `{name}`; the live version is untouched.", name=name)
        if self.lib._meta(name).get("status") == "draft":
            self.lib.delete_skill(name)
            with self.store.conn:
                self.store.conn.execute("update approval set status='rejected' where kind=? and ref=? and status='pending'", (self.KIND, name))
            self._record("discard", name, staged=False)
            return Outcome("discarded", f"Discarded the draft `{name}`.", name=name)
        return Outcome("error", f"`{name}` is live; nothing is waiting to be discarded. Use delete to remove it.", name=name)

    # ------------------------------------------------------------------ delete / restore
    async def delete(self, name: str, *, builtin_ok: bool = False) -> Outcome:
        meta = self.lib._meta(name)
        if meta.get("source") in BUILTIN_SOURCES:   # shipped with Kai: never deletable, whoever asks (`builtin_ok` is kept only so old callers still run)
            return Outcome("error", f"`{name}` ships with Kai and cannot be deleted. You can pause a skill instead.", name=name, extra={"builtin": True})
        self.lib.delete_skill(name)
        self._record("delete", name)
        return Outcome("deleted", f"Deleted `{name}`. It stays in the trash for 30 days; say \"restore {name}\" to bring it back.", name=name)

    async def restore(self, name: str) -> Outcome:
        try:
            self.lib.restore_skill(name)
        except SkillError as e:
            return Outcome("error", str(e), name=name)
        self._record("restore", name)
        return Outcome("restored", f"Restored `{name}`.", name=name)
