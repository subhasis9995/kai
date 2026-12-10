# Build track (PBD-00+) - BMAD-driven application development

Spec: `docs/specs/SPEC-build.md`. Decision: `docs/decisions/ADR-024-bmad-build.md`. Plan source: approved 2026-12-02.
Status marks as in CLAUDE.md. Code lives in `src/backend/kai/build/`, UI in `src/ui/src/features/build/` and `src/ui/src/routes/Build.tsx`.

## Phase 0 - spike (no Kai code, needs the user: costs money)
- [x] PBD-00 (done 2026-12-02, see docs/analysis/ANALYSIS-bmad-spike-2026-12-02.md) Scratch folder run: `npx bmad-method install -m method -t claude-code -y`, `bmad setup`, then `claude -p` in "draft mode" for brief -> PRD -> architecture -> story slicing, then one `bmad-build-auto ticket <id>`. Record exact commands, run time, cost, and whether planning works headless on Windows in `docs/analysis/ANALYSIS-bmad-spike-<date>.md`. Decides D3 in the ADR (headless draft vs another way to ask questions).

## Phase 1 - MVP
- [x] PBD-01 (done 2026-12-02) `build/store.py`: table `build_job` (+ `ACTIVE/WAITING/STOPPED`, `mark_interrupted`). Tests first. dep: none <!-- verify:skip file removed or named by a short path -->
- [x] PBD-02 (done 2026-12-02) `build/tickets.py`: read the BMAD ticket tree into board columns (prefer `tickets.py status --json`, fall back to parsing `tickets.toml` + plan frontmatter). Fixture-tree tests. dep: PBD-00 for real shapes <!-- verify:skip file removed or named by a short path -->
- [x] PBD-03 (done 2026-12-02: service.py, bootstrap.py, prompts.py) `build/service.py` phase machine with a fake runner: bootstrap, planning phases, gates, build loop. dep: PBD-01, PBD-02 <!-- verify:skip file removed or named by a short path -->
- [x] PBD-03b (done 2026-12-02: build/runner.py, ClaudeRunner; real smoke ok, 0.29 USD) Real runner: one `claude -p` call per phase using Delegate's `build_cmd` pieces plus the spike flags (`--permission-mode acceptEdits`, `--add-dir` and `Read(...)` allow rules for the real skills dirs, `Bash(uv:*)` `Bash(python:*)` `Bash(pytest:*)` `Bash(git:*)`, `--max-budget-usd`), stream-json parsing via `delegate.parse_line`, idle timeout, kill tree, ledger record `feature="build"`, `delegate.roots` check, probe for node/uv/claude. Returns `RunResult`. dep: PBD-03
- [x] PBD-04 (done 2026-12-02) Loop caps (BD-L1..L5): 3 revisions per phase, 3 attempts per story, stall rule, job and run budgets, wall clock. dep: PBD-03
- [x] PBD-05 (done 2026-12-02) `build/api.py` + wiring in `services.py` / `webapp.py`. dep: PBD-03 <!-- verify:skip file removed or named by a short path -->
- [x] PBD-06 (done 2026-12-02) `build/tools.py`: `/build` slash word, `/task` develop-an-app routing, chat hooks, status words, catalog card, golden routing rows, `test_one_door` / `test_catalog_coverage` classification, tool with `probe=`. dep: PBD-05 <!-- verify:skip file removed or named by a short path -->
- [x] PBD-07 Work-board provider in `work.py` + `tests/test_work.py` classification. dep: PBD-01
- [x] PBD-08 UI: `/build` list + detail (stepper, kanban, artifact viewer, approve / request changes / pause / stop), `BuildCard` in chat, router entry. dep: PBD-05

## Phase 2 - polish
- [x] PBD-20 Verify phase: code review, e2e tests, retrospective per epic. dep: PBD-04
- [x] PBD-21 Deliver phase: summary, branch, how to run; push/deploy only after explicit approval. dep: PBD-20
- [x] PBD-22 Artifact diff between revisions in the UI. dep: PBD-08

## Phase 3 - acceptance
- [x] PBD-23 Engineering standards: rules in every prompt and the project's CLAUDE.md, deterministic check + bounded fix loop in verify (BD-S1..S4). dep: PBD-20
- [x] PBD-24 Engineering standards for plain `/task` (not only BMAD builds): rules in each task folder's CLAUDE.md (`workspace.prepare_task_branch`), end-of-task check + bounded fix runs (`kai/task_standards.py`, wired in `code_task` and the orchestrator `on_finish`). dep: PBD-23
- [~] PBD-30 Live end-to-end of one small app, behind `KAI_LIVE_BUILD=1` (costs money, needs the user). dep: PBD-21. Prepared: `tests/test_live_build.py` and `docs/guides/manual-test-build.md`; the run itself is waiting for the user.
