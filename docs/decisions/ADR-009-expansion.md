# ADR-009 — Expansion: Claude Code delegate + browser parity

Status: ACCEPTED for build (2026-10-06); implementation notes below. Specs: `docs/specs/SPEC-expansion.md`. Tasks: `docs/tasks/TASKS-expansion.md`.

## Context
Kai already has local models, tiers, policy, ledger, `code_task`, a capable browser
module and a loopback MCP server. The remaining gaps for the stated goals are a general budgeted Claude Code delegate
and broader browser capability (tabs, parallel isolated runs, replay, richer tools, token-efficient perception).

## Decisions
- **D1 Re-implement, do not copy.** Take ideas and observable behavior only; write our own code inside ToolRegistry +
  policy + ledger. Do not adopt a Chromium fork. Any reuse of third-party source needs a licence check recorded here first
  (PX-03).
- **D2 Delegate is separate from `code_task`.** `code_task` = git-branch-per-task coding. `delegate` = general,
  allowlisted-directory, async, budgeted job. Shared helpers (stream parsing, stacks, risky regex) are reused, not forked.
- **D3 Safe by default.** Delegate defaults to read-only `plan` mode; write/shell need tier or approval; directory
  allowlist; budget caps; never skip CLI permissions.
- **D4 Isolation first for parallel browser work.** Per-run contexts by default; shared persistent profile is opt-in.
- **D5 Local-only recordings.** Replay data never leaves disk; retention bounded; secret-entry frames not stored.
- **D6 Imported sessions are least privilege.** Cookies/storage only, per-domain consent, taint-marked, wipeable.
- **D7 High-risk browser primitives (evaluate_js, cookies) default deny** behind per-domain Grants.

## Consequences
Positive: Claude Code does heavy work within budget; external agents can use Kai's browser over MCP; browser runs
become auditable and parallel. Costs: more surface to secure (see X-Q2), disk use for replays, Windows process-tree
handling must be verified live.

## Open items
- Whether `code_task` should later delegate to the new core (not in this track).

## Implementation notes (PX-02, 2026-10-06)
- **Delegate vs `code_task`.** `code_task` (Coder): one git branch per task row, fixed stack tools, reviewed merge. `delegate`:
  any directory under `delegate.roots`, durable job row, `plan` (default) / `edit` / `shell`, own USD cap and monthly cap,
  resumable via `session_id`, cancellable with its whole process tree. They share `coder.STACKS`, `RISKY`, `_extract_delta_text`
  and `aio.stream_process_lines`; neither calls the other.
- **Isolated-context model.** `isolated=True` = a throwaway Chromium profile directory (`<browser>/_isolated/<uuid>`), deleted on
  close and swept at first start; nothing persists, nothing is shared. Default sessions keep one persistent profile per session
  id. `max_active` is capped at 6; clicks/typing/selection on one domain are serialised by a per-domain mutex (single actions,
  not whole form sequences).
- **Replay storage and privacy.** `<browser>/replays/<run>/` with `frames.jsonl`, `frames/*.jpg`, `timeline.jsonl`, `meta.jsonl`;
  local only; frames <= 2 fps, downscaled; typed text never stored (length only); frames dropped while a secret may be visible;
  retention by run count and MB (`browser.replay_max_runs/_mb`); unencrypted at rest (residual risk, see THREAT-MODEL 2.7).
- **Profile import consent.** Cookies only; the caller names exact domains (max 20, no wildcards); only those rows are copied;
  imported domains are remembered and always reviewed before the browser acts on them; wipe removes cookies and the record.
  Chrome app-bound (`v20`) cookies are not importable and are reported, not faked.
- **High-risk browser tools.** New Grant kinds `script` and `cookies`; policy denies those tools without the grant even for a
  present user (D7), then the normal review rules apply.
- **Honest degradation.** `browser_pdf_export` is registered only for headless browsers (probe); replay in attach mode records
  the timeline only and says why; `delegate*` register only when `claude --version` runs.
