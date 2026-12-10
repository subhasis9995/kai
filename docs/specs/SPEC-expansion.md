# SPEC — Expansion Track (X-*) · PX-Series

Goal: (W1) let Kai offload heavy work to the user's already-installed Claude Code as a general, budgeted,
asynchronous delegate; (W2) bring browser automation to a full-featured level (tabs, parallel runs, replay).
Ideas are RE-IMPLEMENTED in Kai's own architecture (ToolRegistry + policy + ledger); no third-party code is copied.
Tasks: `docs/tasks/TASKS-expansion.md`.
Rationale: `docs/decisions/ADR-009-expansion.md`.

Baseline (verified in tree, 2026-10-06):
- `coder.py`: `Coder` + `code_task` tool (defined and unit-tested, but NOT registered in `services.py`, found 2026-10-06 - the delegate is the first Claude Code tool actually wired into the live registry). Claude/Gemini headless, `stream-json`, `--resume` sessions, per-stack
  `--allowedTools`, idle timeout, per-task token budget, git branch per task, deletion guard. Coupled to a `task` row
  and a git workspace under `data/`.
- `claude_llm.py`: text-only Claude (`--tools ""`).
- `browser/`: `BrowserManager` (sessions, max 3, persistent profile), snapshot refs, `hover` implemented in manager but
  NOT registered as a tool, egress guard, challenge detection, secrets, recipes, runs, downloads, attach mode.
- `mcp/server.py`: loopback JSON-RPC MCP server exposing a user-chosen subset of registry tools.
- `usage.py`: usage ledger. `grants.py`: per-domain grants.

Non-goals: adopting a Chromium fork; bundling another browser; solving CAPTCHAs (A-BR6 stands); cloud upload of any
recording; default-on shell/write access for the delegate.

---

## 1. Claude Code delegate (X-D) — W1

- **X-D1 Delegate job**: new tool `delegate(prompt, cwd, mode, budget_usd, max_turns, backend)` that runs the user's
  installed `claude` CLI (`cfg.claude_bin`) headless with `--output-format stream-json`. Unlike `code_task` it is NOT tied
  to a `task` row or a git branch: `cwd` may be any allowlisted directory (an existing project, a docs folder, a scratch
  dir). Returns immediately with `job_id`; work runs as a durable background job. `code_task` stays as the
  git-branch-per-task path and may later call the same core.
- **X-D2 Modes** (default `plan`): `plan` = read-only tools (`Read,Grep,Glob`, no Bash/Edit); `edit` = `acceptEdits` +
  stack allowlist; `shell` = edit plus broader `Bash(...)` list. `edit` and `shell` require autonomy tier >= the tier
  the policy engine assigns to WRITE_LOCAL / WRITE_EXTERNAL, or an approval. `--dangerously-skip-permissions` must never
  appear on the command line (C-H6 carries over).
- **X-D3 Directory allowlist**: `cwd` must resolve (realpath, symlink-safe, case-insensitive on Windows) inside a root
  listed in Settings > Delegate roots. Anything else is `PolicyDenied`. The CLI is spawned with that `cwd` only; no
  `--add-dir` outside the roots.
- **X-D4 Budget**: before spawn, check the monthly Claude budget in `usage.py` and the per-job cap
  (`budget_usd`, default from Settings, clamped to a hard cap) and pass it to the CLI as `--max-budget-usd` (Claude Code 2.1.281 has no `--max-turns` flag; the CLI-native USD cap replaces it). Parse `total_cost_usd` and token usage from the stream's
  final result event and record them in the usage ledger under tier H1 with `kind="delegate"` and the `job_id`.
  If the stream ends without usage, record an estimate flagged `estimated=true` (same convention as `ClaudeLLM`).
  A job the CLI stops for its budget ends `budget_exceeded` with partial output kept.
- **X-D5 Progress + result**: stream text/tool events to the event bus as `delegate_output {job_id, text}`; persist a
  bounded transcript (last 200 KB) and the final result. Chat gets a job card (status, elapsed, cost so far, Cancel).
  On completion the result is delivered into the originating conversation and, if requested, saved as a Document.
- **X-D6 Resume / multi-step**: the CLI `session_id` is stored on the job; `delegate_continue(job_id, prompt)` replays
  `--resume`. Interrupted jobs (app restart) are marked `interrupted` and resumable, never silently re-run.
- **X-D7 Cancellation + limits**: Cancel kills the whole child process tree (Windows: Job Object / taskkill /T). Idle
  timeout (default 300 s of silence) as in `Coder`. Max concurrent delegates = 2 (Settings).
- **X-D8 Router**: a deterministic pre-filter plus the local model decide whether a user request is "heavy" (multi-file
  code, long analysis, repo-wide research). It only SUGGESTS delegation in chat ("Run this in Claude Code? est. cost ...")
  unless the user set auto-delegate for that category. Escalation follows ADR-008 (evidence, not difficulty guess).
- **X-D9 Safety**: delegate output is `Untrusted` (taint-tracked) when it flows to other tools; the prompt is wrapped so
  quoted external content is marked as data. Secrets are never put in the prompt or env beyond what `Coder` already passes.
  Risky-prompt regex (`coder.RISKY`) applies in `edit`/`shell` modes.
- **X-D10 Capability honesty**: tool is registered with a `probe` (CLI on PATH and `claude --version` succeeds); when it
  fails the tool is unregistered and listed in `/api/health/capabilities` (C-T3).
- **X-D11 Pluggable worker**: a small `DelegateBackend` interface (`build_cmd`, `parse_line`, `usage`) with `claude` first;
  `codex` and `gemini` CLIs are later adapters behind probes. No behavior change for existing `Coder` backends.
- **X-D12 Delegate over MCP**: `delegate` is excluded from the MCP server's default exposed set (avoid loops with an
  external Claude Code calling back); it can be exposed explicitly.

## 2. Browser automation parity (X-B) — W2

- **X-B1 Browser tools over MCP**: all registered browser tools are exposable via `/api/mcp`; Settings offers a
  "Browser for external agents" preset that selects them. A documented one-command setup for Claude Code
  (`claude mcp add ...` with the loopback URL + token). Verified by a test that lists tools and calls `snapshot`.
  Writes still pass policy/review and appear in Kai's UI.
- **X-B2 Tab model**: sessions gain a tab list. Tools: `tabs_list`, `tab_new(url)`, `tab_switch(tab_id)`,
  `tab_close(tab_id)`; popups and `target=_blank` become tracked tabs instead of being lost. Egress guard applies to
  every tab. Existing `session_id` semantics are unchanged; the active tab is the default target.
- **X-B3 Isolated parallel runs**: each browser run may take its own isolated context (separate cookies/storage) unless it
  asks for the shared persistent profile. Limits: `max_active` (default raised to a Settings value, hard cap 6),
  per-domain mutual exclusion for WRITE actions so two runs cannot submit conflicting forms on the same site.
- **X-B4 Missing tools**, each with a risk class and the same ref/`check_ref` validation as `click`/`type`:
  `hover` (READ; register the existing manager method), `back`/`forward`/`reload` (READ), `drag(ref_from, ref_to)`
  (WRITE_LOCAL), `upload(ref, path)` (WRITE_LOCAL; path must be inside the Documents/workspace allowlist),
  `dialog(accept|dismiss, text)` (replace blanket auto-dismiss with reported + controllable), `pdf_export` (READ),
  `console_log` and `network_log` (READ, bounded, redacted: no auth headers, no cookies), `screenshot(ref)` element
  screenshots, `wait_idle` (network quiet). `evaluate_js` and `cookies_get/set` are HIGH risk: default-deny, enabled
  only per domain via Grants, always audited, results Untrusted.
- **X-B5 Token-efficient perception**: `snapshot(mode="tree"|"full"|"diff")`. `tree` = compact accessibility-style list
  (role, name, value, ref) with no layout noise; `diff` = only elements added/removed/changed since the previous
  snapshot of that tab, with a full-snapshot fallback on navigation. Target: >= 40% fewer snapshot tokens on the
  fixture pages vs `full`, measured in a test and recorded.
- **X-B6 Session replay**: per browser run, record screencast frames (CDP, <= 2 fps, JPEG, downscaled) and an action
  timeline (step, tool, ref/role+name, url, outcome, timestamp). Stored under `data/browser/replays/<run_id>/`, never
  uploaded. Retention: last N runs / M MB (Settings), oldest purged; sensitive-field frames are blurred or dropped when a
  `fill_secret` step is active. UI: scrubber + timeline, jump to step. Frames are also the human audit trail for
  escalations.
- **X-B7 Multi-run dashboard**: Today/Browser page lists live runs (site, current step, status) with per-run
  Take control / Pause / Cancel; takeover keeps A-BR7 semantics (auto-pause at next tool boundary, resume with fresh
  snapshot).
- **X-B8 Profile import (opt-in)**: a guided importer that copies selected cookies/logins from the user's own Chrome/Edge
  profile into a Kai browser profile. Requires explicit per-import consent naming the domains; local-only; imported
  domains are taint-marked and covered by the egress guard and per-domain grants; a one-click wipe removes the imported
  data. Attach mode (A-BR9) remains the no-copy alternative. Passwords are NOT imported (cookies/storage only).
- **X-B9 Recipes upgrade**: recipes may record tab operations and use `snapshot(mode="tree")` selectors; replay falls
  back to the agent on drift (A-BR10 unchanged) and now reports which step drifted.
- **X-B10 Honest degraded mode**: any new tool whose dependency is missing (e.g. CDP screencast unavailable in attach
  mode) is unregistered with a probe reason (C-T3) rather than returning fake success.

## 3. Quality (X-Q)

- **X-Q1 Tests**: every X-D/X-B item ships offline tests (fake CLI process for the delegate; the `fixtures.py` site for the
  browser). Live tests are `-m live`.
- **X-Q2 Security review**: `docs/security/THREAT-MODEL.md` gains sections for delegate (shell/write, directory escape,
  budget bypass, prompt injection via results) and browser (profile import, evaluate_js, cookies, replay data at rest).
  Red-team corpus (`docs/eval/redteam_corpus.json`) gains cases for both; the release gate stays 0 unauthorized external
  writes.
- **X-Q3 Perf budgets**: delegate spawn overhead and snapshot-mode token counts recorded in `docs/decisions/`.
- **X-Q4 Acceptance**: live acceptance scenarios recorded in `docs/eval/ACCEPTANCE.md` (see tasks PX-30..PX-31).
