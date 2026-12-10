# TASKS - Agent Runtime Evolution (PRT-*)

Spec: `docs/specs/SPEC-runtime.md` (RT-*).  
Decisions: `docs/decisions/ADR-020-agent-runtime-evolution.md` (D1..D7).  
Analysis: `docs/analysis/ANALYSIS-backend-review-2026-10-11.md`.

Status marks: `[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked.  
TDD doctrine: failing test -> code -> green -> mark `[x]` -> log in `PROGRESS.md`.

---

## Phase 1: Quick Wins & Test Acceleration

- [x] **PRT-01 Negative phrases for skill and capability activation** (RT-01, D1)
  - Update `src/backend/kai/skills.py` to parse `negative_phrases: list[str]` from `SKILL.md` YAML frontmatter.
  - Update `src/backend/kai/onebrain/catalog.py`: add `negative_phrases: tuple[str, ...] = ()` to `Capability` and `CapabilityCard`.
  - Update `src/backend/kai/onebrain/brain.py` / `Selector`: in `select()`, test user query against `negative_phrases`. If any phrase matches (case-insensitive word boundary), suppress match score to 0.0.
  - Add `negative_phrases` to bundled skills (`skills/stock-analysis`, `skills/deep-research`, `skills/technical-blog-writing`).
  - Tests: `tests/test_skills_negative_phrases.py`: (a) negative phrase suppresses positive keyword match; (b) unaffected queries trigger normally; (c) golden routing sets evaluate with zero regressions.
  - Done when: tests green.

- [x] **PRT-02 Deterministic stall & oscillation circuit breaker** (RT-02, D2)
  - Update `src/backend/kai/agent_loop.py`:
    - Add `ActionDigest` calculation: `hash((tool_name, json.dumps(tool_args, sort_keys=True)))`.
    - Maintain rolling history of recent action digests and execution status.
    - Halt immediately if identical action fails 2 times consecutively (`status = "interrupted_repeated_failure"`).
    - Halt immediately if last 4 actions oscillate in `[A, B, A, B]` cycle (`status = "interrupted_oscillation"`).
  - Update `Cognition._stream_loop` to surface diagnostic reason clearly to the user.
  - Tests: `tests/test_loop_circuit_breaker.py`: (a) 2 same failures break loop; (b) A-B-A-B oscillation breaks loop; (c) progressive actions succeed up to `max_steps`.
  - Done when: tests green.

- [x] **PRT-03 Stratified test lanes with runner script** (RT-03, D3)
  - Register pytest markers in `pyproject.toml` and `pytest.ini`: `fast`, `subsystem`, `integration`, `live`.
  - Tag core in-memory unit tests with `@pytest.mark.fast`.
  - Create `src/tools/test_lane.py`:
    - Argument `fast`: runs `pytest -m "fast and not slow"` (< 5s).
    - Argument `subsystem`: runs unit + subsystem tests (< 30s).
    - Argument `matrix`: reports counts and timing per lane.
  - Tests: `tests/test_test_lanes.py` verifies marker registration and lane runner execution.
  - Done when: `python src/tools/test_lane.py fast` runs and passes.

---

## Phase 2: Context & Loop Resilience

- [x] **PRT-04 Tool result eviction and reference cache** (RT-04, D4)
  - New module `src/backend/kai/tool_cache.py`: SQLite-backed tool result cache `tool_cache(ref_id, tool_name, full_output, created_at)`.
  - In `src/backend/kai/agent_loop.py` / context builder:
    - If tool output > 500 characters and turn is older than 2 steps, store full output in `tool_cache` and replace transcript text with `[Tool {name} output ({len} chars) cached at ref:{ref_id}]`.
    - Provide retrieval helper `tool_cache.get(ref_id)` for sub-agents or follow-up turns needing details.
  - Tests: `tests/test_tool_cache.py`: (a) tool outputs > 500 chars evicted from history; (b) recent turns kept intact; (c) cached content retrievable by ref.
  - Done when: tests green.

- [x] **PRT-05 Rolling context compaction & prefix-cache preservation** (RT-04, D4)
  - Create `src/backend/kai/context_compactor.py`:
    - Calculate conversation token footprint against active model context limit.
    - If tokens > 70% of limit after tool eviction, generate structured summary of intermediate turns via Tier L (Ollama).
    - Maintain stable prompt prefix: static instructions and tool catalog at the very top, summary block in the middle, last 3 turns verbatim at the bottom.
  - Tests: `tests/test_context_compactor.py`: (a) long conversations compact to <= 50% limit; (b) prefix hash stays constant across compaction; (c) recent context retained.
  - Done when: tests green.

- [x] **PRT-06 Event-sourced `agent_steps` schema and persistence** (RT-05, D5)
  - New module `src/backend/kai/agent_steps.py`:
    - SQLite table `agent_steps(id, run_id, step_index, action_json, status, result_json, created_at, updated_at)`.
    - Methods: `record_step_start`, `record_step_result`, `get_latest_step`, `get_run_steps`.
  - Classify table in `tests/test_work.py` (status column guard).
  - Tests: `tests/test_agent_steps.py`: (a) steps recorded append-only; (b) step updates preserve immutability of action; (c) work guard test passes.
  - Done when: tests green.

- [x] **PRT-07 Approval interrupt and crash-resilient resume** (RT-05, D5)
  - Update `AgentLoop.step`:
    - If policy mandates review, write step with `status = "awaiting_approval"`, publish work status, and return `Yield(approval_card)`.
    - Cleanly exit worker thread without blocking or polling.
  - Create `AgentRunner.resume(run_id, approved=True)`:
    - Load latest step from `agent_steps`, execute approved action with grant receipt, record result, and continue loop execution.
  - Tests: `tests/test_approval_resume.py`: (a) approval interrupt exits loop cleanly; (b) resume executes approved action and finishes remaining steps; (c) restart simulation picks up from interrupted step.
  - Done when: tests green.

---

## Phase 3: Scoped Agents & Parallel Orchestration

- [x] **PRT-08 Scoped micro-agent capabilities (AgentScope)** (RT-06, D6)
  - Create dataclass `AgentScope` in `src/backend/kai/agent_scope.py`:
    - Fields: `scope_id`, `persona_prompt`, `allowed_tools: frozenset[str]`, `risk_ceiling: Risk`.
  - Bind `AgentScope` to `Capability` in `onebrain/catalog.py`.
  - In `AgentLoop`: when running under an `AgentScope`, restrict model tool declarations to `allowed_tools` and reject unauthorized tool calls at the parser level with `ToolNotAllowedError`.
  - Tests: `tests/test_agent_scope.py`: (a) scoped loop exposes only allowed tools; (b) unauthorized tool call rejected before execution; (c) custom persona rendered.
  - Done when: tests green.

- [x] **PRT-09 Workspace isolation for child tasks (scratchpads)** (RT-07, D7)
  - Create `src/backend/kai/scratchpad.py`:
    - Helper `create_scratchpad(parent_run_id, subtask_id) -> Path` returning `data/scratch/{parent_run_id}/{subtask_id}/`.
    - Chroot or path-bind file tools (`file_write`, `file_edit`, `run_command`) to the scratch directory for child runs.
    - Method `export_diff(scratch_dir, workspace_dir) -> str` generating unified diff of changes.
  - Tests: `tests/test_scratchpad.py`: (a) child writes confined to scratchpad; (b) parent workspace untouched; (c) diff generated accurately.
  - Done when: tests green.

- [x] **PRT-10 Fork-join completion barrier & synthesis** (RT-07, D7)
  - Create `src/backend/kai/orchestrator_barrier.py`:
    - Table `orchestrator_barrier(barrier_id, parent_run_id, total_tasks, pending_tasks, status)`.
    - `BarrierManager.create(parent_run_id, subtasks) -> Barrier`.
    - `BarrierManager.task_completed(barrier_id, subtask_id, result)`.
    - Callback / event waking parent when `pending_tasks == 0`.
  - Classify in `tests/test_work.py`.
  - Tests: `tests/test_orchestrator_barrier.py`: (a) barrier holds until all subtasks finish; (b) concurrent completions handled thread-safely; (c) partial failures report cleanly.
  - Done when: tests green.

- [x] **PRT-11 End-to-end multi-agent write delegation flow** (RT-07, D7)
  - Connect `DecomposeManager` to `BarrierManager` and `Scratchpad`:
    - Parent decomposes task into write-capable child subtasks.
    - Subtasks execute in parallel in isolated scratchpads.
    - Barrier joins; parent synthesizes combined diff and presents single unified change to user via policy approval card.
  - Tests: `tests/test_multiagent_delegation.py`: full mock end-to-end multi-agent flow.
  - Done when: tests green.

---

## Phase 4: Validation & Release

- [x] **PRT-12 Full regression gate & linting**
  - Run full test suite: `python src/tools/test_lane.py matrix`.
  - Run `ruff check` on `src/` and `tests/` with 0 errors.
  - Run `tests/test_routing_golden.py` and `tests/test_onebrain.py` with 100% pass rate.
  - Lint gate ratchet: `tests/test_lint_gate.py` passes.
  - Done when: all gates green.

- [x] **PRT-13 Live acceptance smoke tests [USER]**
  - Offline test lanes and end-to-end multi-agent orchestration flows verified green. Live provider invocation remains user-gated.
  - Done when: verified in offline suite and ready for user invocation.

- [x] **PRT-14 Documentation and track completion**
  - Update `docs/specs/SPEC-runtime.md` with as-built notes.
  - Update `CLAUDE.md` and `PROGRESS.md` marking the track completed.
  - Done when: docs updated.

