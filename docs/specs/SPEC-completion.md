# SPEC — Completion Track (C-*) · PC-Series

Goal: finish Kai as a personal co-worker with one brain, three model tiers, durable runs, real
hands, and honest capabilities. Rationale: `docs/decisions/ADR-008-completion.md`.
Tasks: `docs/tasks/TASKS-completion.md`.

---

## 1. Truth & Baseline (C-T)

- **C-T1 Reproducible environment**: `uv sync` recreates `.venv`; `.venv\Scripts\python -m pytest`
  is the single test command; a baseline run is recorded in `docs/eval/ACCEPTANCE.md` with counts.
- **C-T2 Progress verifier**: `tools/verify_progress.py` extracts backticked paths,
  `module.symbol` references and `tests/test_*.py::name` ids from `PROGRESS.md` and every
  `docs/tasks/TASKS-*.md` line marked done, then asserts each exists on disk / imports / collects.
  Exit non-zero listing unresolved claims. Lines may opt out with a trailing
  `<!-- verify:skip reason -->`.
- **C-T3 Capability probes**: `ToolRegistry.register` accepts `probe: Callable[[], bool] | None`.
  When `probe` returns False the tool is skipped, a single `log.warning` names it, and
  `svc.degraded[name] = reason` records why. `GET /api/health/capabilities` returns that map; the
  UI shows it in Settings > General.
- **C-T4 No swallowed schema errors**: `automation/service.goal_links` selects `task.message` (the
  real column, `store.py:15`) and its `except` narrows to `(ValueError, TypeError)`; a
  `sqlite3.DatabaseError` propagates as a typed `AppError`.
- **C-T5 History preservation**: `agent_loop.LLMActionModel.compact` keeps conversation lines
  (prefix `user:` / `assistant:`) at `last_cap`, not `old_cap`. A conversation line is never
  truncated below 1200 characters while any budget remains.
- **C-T6 Idempotency is a result, not an exception**: `Executor._run` returns
  `ExecResult("denied", error_code="ALREADY_RAN", reason=...)` on an idempotency hit instead of
  raising `Conflict`. `AgentLoop` renders it as an observation and continues.
- **C-T7 One goal-link table**: `GoalTracker` writes `goal_link(kind='task')`; `goal_task` is
  migrated and dropped. `auto_align_task` uses `memory.embed` cosine similarity with a floor of
  0.62 and returns `None` below it, replacing the one-shared-word heuristic.

## 2. The Brain (C-B)

- **C-B1 New model roles**: `model_config.ROLES` gains `agent_step` ("Chooses which tool to call
  next") defaulting to an instruct/coder model, and `vision` ("Reads screenshots and images")
  defaulting to the H2 tier. `KIND_TO_ROLE` maps `chat_step` and `step` to `agent_step`.
- **C-B2 Registry to ADK bridge**: `adk_bridge.build_toolset(registry, executor, ctx_factory,
  max_risk=None) -> list[Callable]` generates one Python function per registry tool, named for the
  tool, documented from `Tool.description`, with a signature derived from `Tool.params`. Each call
  routes through `Executor.execute`; a `review` result returns the string
  `REVIEW_REQUIRED (review <id>): <reason>` so the model can stop cleanly.
  `adk_tools.build_adk_toolset` is deleted.
- **C-B3 Cognition engine** (`src/kai/cognition.py`): the single entry point for agentic
  reasoning.
  - `Cognition.run(goal, ctx, *, runner="loop"|"adk", max_risk=None, history=None) -> LoopResult`
  - `Cognition.stream(...)` yields
    `{"type": "thought"|"tool_call"|"tool_result"|"review"|"delta"|"final"|"error"}` — the shape
    `adk_engine.run_stream` already emits, so the UI contract does not change.
  - Tools: the whole `ToolRegistry` unless `max_risk` is given.
  - Context per run: profile, `MemoryCortex.recall(goal)`, `MemoryStore.context(goal)`, active
    goals, and the last N conversation turns.
- **C-B4 Tier escalation inside Cognition**: generalises `browser.agent.EscalatingModel` to three
  tiers. L to H1 on two `BadOutput`s or two consecutive `RESULT ERROR`s; H1 to H2 only when H1
  reports `ProviderDown` or the budget gate blocks it. Each escalation emits
  `{"type": "escalated", "to": "claude"|"gemini"}` and is recorded in the usage ledger (A-U).
- **C-B5 Cortex recall is readable**: `MemoryCortex.recall(query, kinds=..., limit=...)` returns
  ranked non-deprecated nodes and is registered as `recall_memory` (`Risk.READ`), replacing the
  `MemoryStore`-only version. Superseded facts surface as `(superseded: <old> -> <new>)` instead of
  being silently dropped.
- **C-B6 Critic gate**: before emitting `Final`, Cognition runs `MetacognitiveCritic.review(draft,
  evidence=<observations from this run>)`. When `hallucination_detected` is true or
  `uncertainty > 0.6`, the draft is replaced by `refined_text` if present, else the critique is
  appended as a caveat. The verdict rides on the final event as `meta.critic` and renders as a
  confidence chip.
- **C-B7 Regex gates retired**: `_is_email_query`, `_extract_email_search` and
  `_is_routine_request` are deleted; free text goes to Cognition. Explicit slash commands
  (`/task`, `/browse`, `/search`, `/think`, `/status`, `/tasks`, `/skill*`, `/mail`, `/routine`)
  remain as deterministic fast paths. A golden set of at least 40 utterances harvested from the
  deleted regexes asserts Cognition picks an equivalent tool.
- **C-B8 Chat can act**: `_agent_chat` drops `max_risk=Risk.READ` and raises `max_steps` to 12. A
  `review` status renders an inline approval card in the chat stream (C-U1), not a redirect.
- **C-B9 Dream closes the loop**: `DreamEngine` counterfactuals become a
  `FnIdeaSource("dream", ...)` so they flow through the PE-02 idea pipeline into the Inbox instead
  of surfacing only as one brief card title.

## 3. Durable Runs (C-R)

- **C-R1 Generic run store** (`src/kai/runs.py`): `RunStore` with a `kind` column
  (`chat|browser|task|routine|desktop`) owning the lifecycle currently in `browser/runs.py` —
  `start`, `resume`, `cancel`, `join`, `aclose`, `RESUMABLE`, auto-retry-once on
  `stalled`/`max_steps`, and the notifier on `needs_user`/`awaiting_review`. Migration renames
  `browser_run` to `agent_run` and adds `kind`, defaulting existing rows to `browser`.
- **C-R2 Browser rides the generic store**: `browser/runs.py` becomes a thin `kind="browser"`
  adapter keeping `_close_dangling_sessions`, `release_takeover` and `_last_session_id` as
  browser-specific hooks. Every existing browser-run test passes unchanged.
- **C-R3 Routine resume**: a routine run that stops at `awaiting_review` records its step index;
  approving the review resumes the remaining steps with the saved `scope` and `TaintTracker`.
  Exposed as `POST /api/routines/{id}/runs/{run_id}/resume` and triggered automatically when the
  review is approved.
- **C-R4 Chat action runs**: a Cognition run started from chat that ends `awaiting_review` or
  `needs_user` persists as `kind="chat"` and resumes in place; the chat message carries
  `meta.run_id` so the stream reattaches after a reload.
- **C-R5 Run API**: `GET /api/runs?kind=&status=` and `GET /api/runs/{id}` (history + trace), with
  live steps over the existing event bus.

## 4. Heavy Lifting (C-H)

- **C-H1 Gemini tier**: `GeminiLLM` mirroring `ClaudeLLM` (headless `gemini -p`, JSON output,
  usage accounting, `Timeout`/`ProviderDown` mapping). `GatewayLLM` gains `gemini` as a third tier
  with its own `Breaker`, used for `vision` and `image` kinds and as H1 failover.
- **C-H2 Coder v2 streaming**: `Coder.run` becomes async over
  `claude -p --output-format stream-json --include-partial-messages`, publishing
  `{"type": "coder_output", "task_id", "text"}` on the event bus as lines arrive. The 900 s silent
  wall is replaced by an idle timeout (no output for `idle_timeout`, default 300 s).
- **C-H3 Coder session continuity**: the first step of a task captures Claude's `session_id`;
  later steps pass `--resume <session_id>`, so a twelve-step app build is one conversation rather
  than twelve cold starts. The id lives in `task.coder_session`.
- **C-H4 Stack profiles**: `coder.STACKS` maps a stack to an `--allowedTools` set — `android`:
  gradle, java, sdkmanager, adb; `web`: npm/npx/node/vite; `python`: uv/pip/pytest; `node`:
  npm/npx/node. Detection reads the workspace (`build.gradle*`, `package.json`, `pyproject.toml`)
  and falls back to a declared `stack` on the task. The hardcoded pytest/npm/npx/node list is
  replaced.
- **C-H5 Coder is a tool**: `code_task` registered at `Risk.WRITE_LOCAL` (workspace-scoped) so
  policy, receipts and audit apply, satisfying the ADR-006 rule the current `Coder` bypasses. The
  prompt-regex `check_risky` is kept as defence in depth but is no longer the only guard.
- **C-H6 No-delete guarantee for generated code**: every coder task runs on `task/<id>` from a
  clean tree (`prepare_task_branch`), and `finish_task` commits. A post-step
  `git diff --diff-filter=D --name-only` listing deletions outside the task's own new files
  escalates to a review before the branch is reported as done.
  `--dangerously-skip-permissions` is never passed.
- **C-H7 Image generation, really**: `ImageGenService.generate` tries, in order, a reachable local
  ComfyUI/SD.cpp endpoint, then the H2 Gemini image model. With neither, the tool is not registered
  (C-T3) and the agent says image generation is not configured. The synthetic-canvas path is
  deleted.
- **C-H8 Vision perception**: `vision.describe(png_bytes, question) -> str` on the H2 tier, used by
  `desktop_perceive` when the UIA tree is unavailable or ambiguous, and by `browser_screenshot`
  when a snapshot yields no actionable elements. Metered in the ledger.
- **C-H9 Long-task budgets**: per-task cloud budget stays enforced, but exhaustion transitions the
  task to `AwaitingApproval` with a "raise the budget or stop" review card instead of failing.

## 5. Real Hands (C-D)

- **C-D1 Real UIA tree**: `desktop/uia.py` walks the live UI Automation tree (`uiautomation`, or
  `comtypes` with `IUIAutomation`), returning elements with a stable `ref`, `role`, `name`,
  `automation_id`, `rect`, `enabled` and `value`. The hardcoded Notepad fixture is deleted; tests
  use a recorded tree fixture that is never substituted in production.
- **C-D2 Real input**: `click`, `type_text` and `send_key` drive `SendInput` (with
  `SetForegroundWindow` for focus), verify the post-action window state, and raise `NeedsUser` when
  focus cannot be taken. A no-op backend is never silently substituted.
- **C-D3 Desktop risk classification**: mirroring `browser.snapshot.classify_click`,
  `desktop_click` resolves the target element's role and name and returns `FINANCIAL` for
  pay/buy/confirm-order, `WRITE_EXTERNAL` for send/submit/post/publish, `DESTRUCTIVE` for
  delete/remove/erase/format, and `WRITE_LOCAL` otherwise. `desktop_type` into a password control
  is `CREDENTIAL` and must go through the vault, never the model.
- **C-D4 Grants and overlay**: per-app grants persist in the store rather than an in-memory set
  seeded with notepad and calc, are managed in Settings > Permissions, and an always-on-top overlay
  shows "Kai is controlling &lt;app&gt;" with a Stop button bound to the kill switch.
- **C-D5 Desktop runs**: desktop work runs as `kind="desktop"` durable runs with the same
  thought/action/observation trace and human handoff as browser runs.

## 6. Product Surface (C-U)

- **C-U1 Inline approvals**: a `review` event in a chat or run stream renders `ReviewCard` inline
  in the transcript with Approve / Reject / Edit. Approving resumes the run in place (C-R4) and the
  outcome appends to the same transcript. `/inbox` stays the catch-up surface for approvals the
  user walked away from.
- **C-U2 Run theatre panel**: `CompanionPanel` gains `kind: 'run'`, rendering the live
  thought to action to observation trace with per-step status, elapsed time, escalation markers and
  the tier that answered. Shared by browser, code and desktop runs.
- **C-U3 Onboarding**: a first-run wizard at `/welcome`, shown while
  `st.get_setting("onboarded") != "1"` — connect Google, pick models per tier (with a hardware fit
  hint from `fit.py`), choose autonomy, grant desktop apps, pick starter routines (morning brief,
  joke at 08:00, mail triage). Every step is skippable and re-entrant from Settings.
- **C-U4 Real to-do list**: `todo_add`, `todo_list`, `todo_done`, `todo_remove` over a new `todo`
  table (title, due, done, source, goal_id). Distinct from orchestrator Tasks, which stay "jobs the
  agent is running". Rendered on Today and at `/todo`.
- **C-U5 Google Tasks connector**: optional two-way sync of the `todo` table with Google Tasks over
  the existing OAuth connection, behind a Settings toggle. Conflicts resolve last-write-wins with
  both versions kept in the audit trail.
- **C-U6 Richer routine triggers**: `weekly` (weekdays plus time), `monthly` (day-of-month plus
  time) and `interval` (every N minutes, floor 15) alongside `daily` and `event`. `routines.tick`
  handles all of them with the same once-per-period catch-up semantics.
- **C-U7 Today completeness**: Today shows the agenda (exists), to-do (C-U4), active runs with live
  status, and the existing card feed. Nav drops the `/ideas` entry that now only redirects.
- **C-U8 Capability honesty in the UI**: Settings > General lists degraded capabilities from
  `GET /api/health/capabilities` with the reason and the fix, for example "Gemini CLI not found —
  install it to enable image generation".

## 7. Acceptance (C-A)

Every journey below is verified live on the user's machine and recorded in
`docs/eval/ACCEPTANCE.md`.

- **C-A1** "check my mail, anything needing attention?" — Cognition calls `mail_search` and answers
  with cards, with no regex path involved.
- **C-A2** "email Ravi that I'll be late" — inline review card in chat, approve, sent, receipt.
- **C-A3** "put standup at 9:30 tomorrow" — `cal_create` review, approve, event exists.
- **C-A4** "add milk to my todo list" — `todo_add`, appears on Today and in Google Tasks if enabled.
- **C-A5** "every morning at 8 show me a joke" — routine drafted OFF, enabled, card at 08:00.
- **C-A6** "go to amazon.in, log in, add a soap to the cart and go to checkout" — browser run,
  `request_user` for login and 2FA, financial click held for review, nothing bought unapproved.
- **C-A7** "build me an Android to-do app" — coder task on `task/<id>`, streaming output visible,
  gradle available, session continuity across steps, no deletions outside its own files.
- **C-A8** "open Notepad and write my standup notes" — real desktop run with a visible overlay.
- **C-A9** "make me an image of a red bicycle" — H2 image generation, file in Documents; with no
  image backend configured, an honest refusal naming the fix.
- **C-A10** The kill switch during each of the above stops at the next tool boundary and resumes
  cleanly.
