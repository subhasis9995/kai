# TASKS — Completion Track (PC-Series)

Same protocol as `TASKS.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; strict TDD;
log to `PROGRESS.md`; update `NEXT`).
Specs: `docs/specs/SPEC-completion.md`. Rationale: `docs/decisions/ADR-008-completion.md`.
Architecture: `docs/ARCHITECTURE.md`.

## Definition of Done for EVERY task here
- Strict TDD: failing test, then code, then green, then `[x]` here, then a `PROGRESS.md` line, then `NEXT`.
- Every external LLM call metered in the usage ledger (A-U) with its tier recorded.
- Every side effect through `ToolRegistry` + `Executor` (ADR-006). No direct provider, browser, shell or git calls.
- Zero new ruff findings; `src/tools/verify_progress.py` green; `ui/` tsc + eslint + vitest green.
- A capability that cannot really work is NOT registered (C-T3). Never return success for an action not taken.

## Tier doctrine (ADR-008 D1) — apply to every model call added here
| Tier | Engine | Use for |
|---|---|---|
| **L** | Ollama local | classification, extraction, short summaries, embeddings, first tool-call attempt |
| **H1** | Claude CLI | planning, review, reflection, code generation, long-horizon tool reasoning |
| **H2** | Gemini CLI / Google API | image generation, vision, grounded search, H1 failover |

Start at L. Escalate on evidence, not on guesswork. Claude cannot generate images — modality picks
the tier, not difficulty.

---

## Phase C0 — Truth & Baseline (PC-01..PC-08)
Nothing below this line is trustworthy until the tree and the log agree.

- [x] PC-01 · Recreate `.venv` via `uv sync`; record a baseline `pytest` count and any failures in `docs/eval/ACCEPTANCE.md` · spec: C-T1
- [x] PC-02 · `src/tools/verify_progress.py`: parse done-marked claims in `PROGRESS.md` + `TASKS-*.md`, assert named paths/symbols/test-ids resolve; wire into the lint gate · spec: C-T2 · test: `tests/test_verify_progress.py`
- [x] PC-03 · `ToolRegistry.register(probe=...)` + `svc.degraded` map + `GET /api/health/capabilities`; unregister `desktop_*` and `imagegen` behind probes that currently fail · deps: PC-01 · spec: C-T3 · test: `tests/test_tools_registry.py`, `tests/test_capabilities_api.py`
- [x] PC-04 · Fix `goal_links` to select `task.message`; narrow its `except` so schema errors surface · deps: PC-01 · spec: C-T4 · test: `tests/test_automation_service.py`
- [x] PC-05 · `LLMActionModel.compact` preserves conversation lines at `last_cap` (default-chat memory bug) · deps: PC-01 · spec: C-T5 · test: `tests/test_agent_loop.py`, `tests/test_chat_agent_routing.py`
- [x] PC-06 · `Executor._run` returns `ALREADY_RAN` as an `ExecResult` instead of raising `Conflict`; `AgentLoop` renders and continues · deps: PC-01 · spec: C-T6 · test: `tests/test_executor.py`, `tests/test_agent_loop.py`
- [x] PC-07 · Migrate `goal_task` into `goal_link(kind='task')`, drop the table; `auto_align_task` uses embedding similarity with a 0.62 floor · deps: PC-04 · spec: C-T7 · test: `tests/test_goal_tracker.py`
- [x] PC-08 · Reconcile `PROGRESS.md`/`TASKS-agent.md` P44 entries with reality (P44-01/02/03 are stubs); mark them `[!]` with a pointer to PC-31..PC-35 and PC-28 · deps: PC-02 · spec: C-T2

## Phase C1 — The Brain (PC-09..PC-18)
The highest-leverage phase. One loop, one tool surface, three tiers.

- [x] PC-09 · `model_config`: add `agent_step` and `vision` roles; map `chat_step`/`step` to `agent_step`; defaults per tier · deps: PC-01 · spec: C-B1 · test: `tests/test_model_config.py`
- [x] PC-10 · `src/backend/kai/adk_bridge.py`: generate ADK `FunctionTool`s from `ToolRegistry`, every call through `Executor`, `review` returned as a clean string; delete `adk_tools.build_adk_toolset` · deps: PC-09 · spec: C-B2 · test: `tests/test_adk_bridge.py` <!-- verify:skip file removed or named by a short path -->
- [x] PC-11 · `src/backend/kai/cognition.py`: `Cognition.run`/`.stream` over the full registry, `runner="loop"|"adk"`, context assembly (profile, cortex, memory, goals, turns) · deps: PC-10 · spec: C-B3 · test: `tests/test_cognition.py`
- [x] PC-12 · Three-tier escalation in Cognition (generalise `EscalatingModel`), `escalated` events, ledger records the tier that answered · deps: PC-11, PC-24 · spec: C-B4 · test: `tests/test_cognition_escalation.py`
- [x] PC-13 · `MemoryCortex.recall()` + register as `recall_memory`, superseding the `MemoryStore`-only version; surface superseded facts · deps: PC-11 · spec: C-B5 · test: `tests/test_memory_cortex.py`
- [x] PC-14 · Wire `MetacognitiveCritic` as Cognition's pre-`Final` gate; `meta.critic` on the final event · deps: PC-11 · spec: C-B6 · test: `tests/test_metacognition.py`, `tests/test_cognition.py`
- [x] PC-15 · Delete `_is_email_query`/`_extract_email_search`/`_is_routine_request`; free text goes to Cognition; keep slash commands; golden set of 40+ utterances from the deleted regexes · deps: PC-11 · spec: C-B7 · test: `tests/test_chat_golden_intents.py`
- [x] PC-16 · `_agent_chat`: full registry, `max_steps=12`, `review` becomes an inline card event · deps: PC-15, PC-22 · spec: C-B8 · test: `tests/test_chat_agent_routing.py`
- [x] PC-17 · `/think`, `/brain`, `/react` and orchestrator `adk`-weighted steps route to Cognition with `runner="adk"`; retire the standalone `CognitiveAgent` entry points · deps: PC-11 · spec: C-B3 · test: `tests/test_chat_ladder.py`, `tests/test_orchestrator.py`
- [x] PC-18 · `DreamEngine` counterfactuals become `FnIdeaSource("dream", ...)` feeding the Inbox · deps: PC-13 · spec: C-B9 · test: `tests/test_dream.py`, `tests/test_ideas_dream.py`

## Phase C2 — Durable Runs Everywhere (PC-19..PC-23)

- [x] PC-19 · Extract `src/backend/kai/runs.py` (`RunStore`, `kind` column, migrate `browser_run` to `agent_run`) from `browser/runs.py` · deps: PC-01 · spec: C-R1 · test: `tests/test_runs.py`
- [x] PC-20 · `browser/runs.py` becomes a `kind="browser"` adapter; all existing browser-run tests pass unchanged · deps: PC-19 · spec: C-R2 · test: `tests/test_browser_runs.py`
- [x] PC-21 · Routine resume after approval (step index + saved scope + taint), API endpoint and automatic resume on review approval · deps: PC-19 · spec: C-R3 · test: `tests/test_routines.py`
- [x] PC-22 · Chat action runs persist as `kind="chat"` and resume in place; `meta.run_id` on the message so the stream reattaches · deps: PC-19, PC-11 · spec: C-R4 · test: `tests/test_chat_runs.py`
- [x] PC-23 · `GET /api/runs` and `GET /api/runs/{id}`; live steps on the event bus per kind · deps: PC-19 · spec: C-R5 · test: `tests/test_runs_api.py`

## Phase C3 — Heavy Lifting (PC-24..PC-30)

- [x] PC-24 · `GeminiLLM` (headless `gemini -p`, JSON, usage, typed errors) + `gemini` tier in `GatewayLLM` with its own breaker · deps: PC-01 · spec: C-H1 · test: `tests/test_gemini_llm.py`, `tests/test_gateway_llm.py`
- [x] PC-25 · Coder v2: async `stream-json` with `--include-partial-messages`, live `coder_output` bus events, idle-based timeout · deps: PC-01 · spec: C-H2 · test: `tests/test_coder.py`
- [x] PC-26 · Coder session continuity: capture and `--resume` Claude's `session_id` in `task.coder_session` · deps: PC-25 · spec: C-H3 · test: `tests/test_coder.py`
- [x] PC-27 · `coder.STACKS` allowlist profiles (android/web/python/node) + workspace stack detection, replacing the hardcoded tool list · deps: PC-25 · spec: C-H4 · test: `tests/test_coder_stacks.py`
- [x] PC-28 · Register `code_task` as a `Risk.WRITE_LOCAL` tool; add the deletion guard (`git diff --diff-filter=D` outside the task's own files escalates to review) · deps: PC-25, PC-27 · spec: C-H5, C-H6 · test: `tests/test_coder_tool.py`
- [!] PC-29 · Skipped by user decision (2026-09-29): no image-generation need right now. Real image generation: ComfyUI/SD.cpp endpoint, else H2 Gemini image model, else unregistered; delete the synthetic canvas · deps: PC-24, PC-03 · spec: C-H7 · test: `tests/test_imagegen.py`
- [!] PC-30 · Skipped by user decision (2026-09-29), same reason as PC-29. `vision.describe()` on H2, used by `desktop_perceive` and `browser_screenshot` fallbacks; metered · deps: PC-24 · spec: C-H8 · test: `tests/test_vision.py`

## Phase C4 — Real Hands (PC-31..PC-35)
Do not start before PC-03 has taken the stubs out of the registry.

- [x] PC-31 · Real UIA tree walk (`uiautomation`/`comtypes`), stable refs, recorded-tree test fixture, hardcoded Notepad fixture deleted · deps: PC-03 · spec: C-D1 · test: `tests/test_uia_tree.py`
- [x] PC-32 · Real input via `SendInput` + `SetForegroundWindow`, post-action verification, `NeedsUser` when focus cannot be taken · deps: PC-31 · spec: C-D2 · test: `tests/test_uia_input.py`
- [x] PC-33 · `classify_desktop_click` risk function (financial/external/destructive/local) and `CREDENTIAL` typing through the vault · deps: PC-32 · spec: C-D3 · test: `tests/test_uia_risk.py`
- [x] PC-34 · Persisted per-app grants + Settings > Permissions UI + always-on-top "controlling" overlay wired to the kill switch · deps: PC-33 · spec: C-D4 · test: `tests/test_grants.py`, vitest `PermissionsSettings.test.tsx`
- [x] PC-35 · Desktop work as `kind="desktop"` durable runs with trace and handoff · deps: PC-34, PC-19 · spec: C-D5 · test: `tests/test_desktop_runs.py`

## Phase C5 — Product Surface (PC-36..PC-42)

- [x] PC-36 · Inline `ReviewCard` in the chat/run transcript with Approve/Reject/Edit, resuming the run in place · deps: PC-22, PC-16 · spec: C-U1 · test: vitest `src/ui/src/features/chat/InlineReview.test.tsx`
- [x] PC-37 · `CompanionPanel` gains `kind: 'run'` — live thought/action/observation theatre with status, elapsed, escalation and answering tier · deps: PC-23 · spec: C-U2 · test: vitest `src/ui/src/features/companion/RunTheatre.test.tsx`
- [x] PC-38 · `/welcome` onboarding wizard (Google, models per tier with fit hints, autonomy, app grants, starter routines); skippable, re-entrant · deps: PC-03 · spec: C-U3 · test: vitest `src/ui/src/routes/Welcome.test.tsx`, `tests/test_onboarding_api.py`
- [x] PC-39 · `todo` table + `todo_add`/`todo_list`/`todo_done`/`todo_remove` tools + `/todo` route + Today widget · deps: PC-01 · spec: C-U4 · test: `tests/test_todo.py`, vitest `src/ui/src/routes/Todo.test.tsx`
- [x] PC-40 · Google Tasks two-way sync behind a Settings toggle, last-write-wins with both versions audited · deps: PC-39 · spec: C-U5 · test: `tests/test_google_tasks.py`
- [x] PC-41 · Routine triggers `weekly`, `monthly`, `interval` (floor 15 min) with catch-up semantics · deps: PC-21 · spec: C-U6 · test: `tests/test_routines.py`
- [x] PC-42 · Today: to-do widget + active-runs strip; drop the `/ideas` nav entry; Settings > General shows degraded capabilities · deps: PC-39, PC-23, PC-03 · spec: C-U7, C-U8 · test: vitest `src/ui/src/routes/Today.test.tsx`, `src/ui/src/components/Sidebar.test.tsx`

## Phase C6 — Harden & Accept (PC-43..PC-46)

- [ ] PC-43 · LIVE acceptance C-A1..C-A10 on the user's machine (needs Ollama + Claude CLI + Gemini CLI + Google connected); record results · deps: all above · spec: C-A1..C-A10 · doc: `docs/eval/ACCEPTANCE.md`
- [ ] PC-44 · Re-run `src/tools/bench_agent.py` performance budgets after the Cognition rewrite; update `docs/decisions/bench-agent.json` · deps: PC-43 · spec: C-A10
- [ ] PC-45 · Security review of the new surfaces (desktop input, Gemini egress, coder allowlists, inline approvals) · deps: PC-43 · doc: `docs/security/`
- [ ] PC-46 · Reconcile all ADRs/SPECs/TASKS with the delivered tree; `verify_progress` green across every track · deps: PC-45 · spec: C-T2

---

## Critical path
`PC-01 → PC-02/03 → PC-09 → PC-10 → PC-11 → PC-24 → PC-12 → PC-19 → PC-22 → PC-15/16 → PC-36`

Everything in C3 beyond PC-24 and all of C4 can run in parallel with C1 once PC-03 has landed.
C5 depends on C1 and C2 for its data, but PC-38 (onboarding) and PC-39 (to-do) are independent and
are the cheapest visible wins if you want something shippable early.
