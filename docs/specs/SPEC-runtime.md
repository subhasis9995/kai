# SPEC - Agent Runtime Evolution (RT-*) · PRT-series

Why: Post-hardening runtime improvements derived from the backend review (`ANALYSIS-backend-review-2026-10-11.md`).  
Decisions: `docs/decisions/ADR-020-agent-runtime-evolution.md` (D1..D7).  
Tasks with step-by-step implementation: `docs/tasks/TASKS-runtime.md` (PRT-01..PRT-15).

Project invariants that strictly hold:
1. Every model call goes through `GatewayLLM` and the usage ledger (A-U).
2. Every side effect goes through `ToolRegistry` + `Executor` + `Policy` (P34).
3. Model tier doctrine L/H1/H2 (ADR-008 D1).
4. New tables with a `status` column must be classified in `tests/test_work.py`.
5. Tests must be offline, deterministic, and green before marking tasks done.

---

## 1. Skill & Capability Precision (RT-01)

### RT-01 Negative Phrases for Skill & Capability Suppression
- **Format**: `SKILL.md` frontmatter accepts `negative_phrases: list[str]`. `Capability` in `onebrain/catalog.py` accepts `negative_phrases: tuple[str, ...] = ()`.
- **Matching Rule**: Case-insensitive substring match with word boundary consideration. If any phrase in `negative_phrases` appears in the normalized user prompt, the skill/capability match score is forced to `0.0` (or `None`).
- **Precedence**: Negative suppression executes *before* embedding similarity or keyword scoring.
- **Acceptance Tests**:
  - A skill with `negative_phrases: ["competitor research"]` does not trigger when user asks *"Do competitor research on Acme"*, even if keywords like *"research"* have high IDF overlap.
  - Query without the negative phrase triggers the skill normally.
  - Regression routing datasets (`routing.jsonl`, etc.) evaluate with zero drops.

---

## 2. Loop Safety & Continuation Circuit Breakers (RT-02)

### RT-02 Deterministic Stall & Oscillation Circuit Breaker
- **Location**: `src/kai/agent_loop.py` (`AgentLoop.run` / `AgentLoop.step`).
- **Action Fingerprinting**: Compute SHA-256 digest of `(tool_name, json.dumps(tool_args, sort_keys=True))`.
- **Stall Condition (2 Failures)**: If the same action digest returns a non-zero error or failure result 2 times consecutively, the loop halts immediately: `status = "interrupted_repeated_failure"`, yielding a diagnostic message.
- **Oscillation Condition (A-B-A-B)**: Maintain a sliding window of the last 4 action digests. If `digest[t] == digest[t-2]` and `digest[t-1] == digest[t-3]`, the loop halts with: `status = "interrupted_oscillation"`.
- **Semantic Verdict (Tier L)**:
  - If actions succeed but the output or file state produces zero diff for 2 consecutive turns, invoke a fast Tier L (Ollama) verification:
    ```json
    {"has_progress": false, "reason": "Repeated read without state change"}
    ```
  - If `has_progress == false`, halt with `status = "interrupted_no_progress"`.
- **Acceptance Tests**:
  - Agent attempting the same failing `run_command` twice halts on step 2 with `interrupted_repeated_failure`.
  - Agent alternating between `read_file` and `list_dir` twice halts with `interrupted_oscillation`.
  - Normal progressive execution runs up to `max_steps` without false stalls.

---

## 3. Stratified Test Lanes (RT-03)

### RT-03 Test Lane Markers and Runner Matrix
- **Configuration**: In `pyproject.toml` and `pytest.ini`, register markers:
  - `fast`: Zero I/O, pure in-memory unit tests and mock logic (< 5s).
  - `subsystem`: SQLite operations, internal process managers, state machines (< 30s).
  - `integration`: Real Ollama models, external subprocesses, network adapters.
  - `live`: Metered external API calls requiring real credentials (`KAI_LIVE_*`).
- **Matrix Script**: `scripts/test_lane.py`:
  - `python scripts/test_lane.py fast` runs `pytest -m "fast and not slow"`.
  - `python scripts/test_lane.py full` runs the complete offline test suite.
  - `python scripts/test_lane.py matrix` outputs timing, test counts, and pass/fail summary per lane.
- **Acceptance Tests**:
  - `python scripts/test_lane.py fast` completes in under 10 seconds.
  - Existing 3,500+ tests pass without regression under `test_lane.py full`.

---

## 4. Context Compaction & Prefix Caching (RT-04)

### RT-04 Two-Tier Context Compaction
- **Trigger**: When estimated tokens in `history` exceed `0.70 * model_context_limit`.
- **Level 1 — Tool Eviction (Lossless)**:
  - For tool outputs in turns older than 2 steps, if output length exceeds 500 characters, store raw output in SQLite `tool_cache(ref_id, full_text)` and replace prompt text with:
    `[Tool result: {tool_name} completed ({len} chars). Cached at ref:{ref_id}]`.
- **Level 2 — Rolling Summary**:
  - If Level 1 still leaves tokens > 70%, extract turns from index `1` to `len - 3`.
  - Summarize those turns into a structured `SummaryBlock` via Tier L:
    ```markdown
    ## Prior Progress Summary
    - Attempted: ...
    - Key Findings: ...
    - Current Obstacles: ...
    ```
  - Prepend `SummaryBlock` after system instructions and append the last 3 dialogue turns verbatim.
- **Prefix Cache Integrity**:
  - The static system instructions, tool signatures, and goal header are never modified or shifted, preserving Claude's `cache_read_input_tokens` and Ollama KV reuse.
- **Acceptance Tests**:
  - A mock 20-turn conversation with massive tool outputs shrinks below token threshold.
  - Evicted tool results can be retrieved by reference ID.
  - System prompt prefix hash remains identical across compaction passes.

---

## 5. Event-Sourced Agent Steps & Approval Resumes (RT-05)

### RT-05 Step Ledger & Crash-Resilient Interrupts
- **Schema**:
  ```sql
  CREATE TABLE IF NOT EXISTS agent_steps (
      id TEXT PRIMARY KEY,
      run_id TEXT NOT NULL,
      step_index INTEGER NOT NULL,
      action_json TEXT NOT NULL,
      status TEXT NOT NULL, -- running, awaiting_approval, completed, failed
      result_json TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      UNIQUE(run_id, step_index)
  );
  CREATE INDEX IF NOT EXISTS idx_agent_steps_run ON agent_steps(run_id);
  ```
- **Execution Flow**:
  1. `AgentLoop.step()` writes `agent_steps` row with `status = "running"`.
  2. If the policy engine mandates review (`Risk >= WRITE_EXTERNAL` or tainted write), update row to `status = "awaiting_approval"` and cleanly exit the run loop.
  3. Work row in `work` table reflects status `waiting_approval` with the approval receipt.
  4. On user approval (`POST /api/work/{source}/{id}/approve`), `AgentRunner.resume(run_id)` loads the last step from SQLite, marks it `completed` with the user grant, and continues the loop from `step_index + 1`.
  5. If the server process is killed while `awaiting_approval`, restart resumes without data loss or re-running prior steps.
- **Acceptance Tests**:
  - Approval interruption saves step state to DB and terminates the Python async task.
  - Resume executes only the approved tool and continues subsequent steps.
  - Simulated process kill and restart correctly picks up from the interrupted step.
  - Classification test in `tests/test_work.py` passes for `agent_steps`.

---

## 6. Scoped Micro-Agent Capabilities (RT-06)

### RT-06 Scoped Personas and Tool Allowlists
- **Dataclass Extension**:
  ```python
  @dataclass(frozen=True)
  class AgentScope:
      scope_id: str
      persona_prompt: str
      allowed_tools: frozenset[str]
      risk_ceiling: Risk = Risk.WRITE_LOCAL
  ```
- **Capability Integration**:
  - `Capability` in `onebrain/catalog.py` optionally binds an `AgentScope`.
  - When `AgentLoop` initializes with an `AgentScope`, it overrides the generic persona prompt and filters `ToolRegistry.active_tools()` so only tools in `allowed_tools` are passed to the model and policy.
- **Security Boundary**:
  - An attempt by the LLM to call a tool outside `allowed_tools` is rejected immediately by the loop parser with `ToolNotAllowedError`, before reaching the executor.
- **Acceptance Tests**:
  - Scoped agent with `allowed_tools={"web_search", "read_page"}` cannot invoke `run_command` or `file_write`.
  - Persona instructions are rendered in the prompt header.

---

## 7. Fork-Join Sub-Agent Orchestration (RT-07)

### RT-07 Parallel Sub-Agents with Isolated Workspaces & Barriers
- **Orchestration Primitive**:
  - `DecomposeManager.spawn_subtasks(parent_run_id, subtasks: list[SubtaskSpec]) -> Barrier`.
- **Workspace Isolation**:
  - Subtasks requesting `Risk.WRITE_LOCAL` receive a dedicated scratchpad path: `data/scratch/{parent_run_id}/{subtask_id}/`.
  - Tools `file_write`, `file_edit`, `run_command` in the subtask are chrooted / rooted to this scratch directory.
- **Completion Barrier**:
  - Table `orchestrator_barrier(barrier_id, parent_run_id, pending_count, status)`.
  - Subtasks run concurrently via `asyncio.gather` / worker pool.
  - As each subtask finishes, decrement `pending_count`. When `pending_count == 0`, transition barrier to `ready`.
- **Synthesis Phase**:
  - The parent agent is notified with all subtask summaries and generated artifact paths.
  - Parent synthesizes the final result and stages any file writes to the main workspace under standard policy review.
- **Acceptance Tests**:
  - Parallel subtasks write files to isolated scratch directories without colliding.
  - Barrier waits for all subtasks to finish before waking parent.
  - Single subtask failure marks barrier as `completed_partial` with error reporting.

---

## 8. As-Built Architecture & Verification

All 7 core runtime capabilities have been implemented, tested offline, and integrated:

1. **RT-01 Skill Negative Triggers**: `src/kai/skills.py`, `src/kai/onebrain/catalog.py`, `src/kai/onebrain/selector.py`.
2. **RT-02 Deterministic Circuit Breaker**: `src/kai/agent_loop.py` (`interrupted_oscillation`, `interrupted_repeated_failure`).
3. **RT-03 Stratified Test Lanes**: `pyproject.toml` markers, `scripts/test_lane.py` runner script with `fast`, `subsystem`, `integration`, and `matrix` options.
4. **RT-04 Context Optimization**:
   - `src/kai/tool_cache.py`: SQLite tool result cache with eviction for results >500 chars older than 2 turns.
   - `src/kai/context_compactor.py`: Rolling compaction with immutable system prefix retention for KV caching.
5. **RT-05 Durable Step Persistence & Interrupt Resume**:
   - `src/kai/agent_steps.py`: Append-only SQLite `agent_steps` table.
   - `src/kai/agent_runner.py`: Crash-resilient step tracking, approval interruption, and seamless resume.
6. **RT-06 Scoped Micro-Agent Capabilities**:
   - `src/kai/agent_scope.py`: `AgentScope` with immutable persona, tool allowlist, and `ToolNotAllowedError` guard.
7. **RT-07 Fork-Join Multi-Agent Orchestration**:
   - `src/kai/scratchpad.py`: Sandboxed directory confinement and unified diff generation.
   - `src/kai/orchestrator_barrier.py`: Thread-safe fork-join completion barrier (`orchestrator_barrier` table).
   - `src/kai/multiagent_delegation.py`: End-to-end multi-agent orchestration coordinating scratchpad isolation and barrier joining.

