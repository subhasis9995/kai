# ADR-020 - Agent Runtime Evolution (Post-Hardening Reference Patterns)

Status: accepted for planning (2026-10-12).  
Context: Post-PH hardening review of the agent runtime.  
Spec: `docs/specs/SPEC-runtime.md` (RT-*).  
Tasks: `docs/tasks/TASKS-runtime.md` (PRT-*).

---

## Context

During the 2026-10-11 backend review, eight structural capabilities were identified as "bigger than a quick fix" and deferred from the hardening track (`TASKS-hardening.md`):
1. Checkpointed agent state with interrupts for approvals
2. Token-counted context compaction with summaries
3. Goal mode continuation verdicts (pause on 2 no-progress / 3 same failures)
4. Child-agent orchestration with completion barriers
5. Agent profiles (persona + tool allowlist)
6. `negative_phrases` for skill activation
7. Obsidian-compatible memory export
8. Stratified test lanes with a test-matrix runner

### Trade-offs and design choices

The usual way to solve these problems adds heavy abstraction layers. We avoid these pitfalls:
- Graph engines with complex state serialization and frequent checkpoint repair routines.
- Naive transcript summarization and lossy text compression that can alter fetched evidence.
- A post-turn LLM judge executed after every single turn, adding 1–2 seconds of latency and substantial token burn.
- A redundant multi-column database subsystem for agent profiles that duplicates the skill system.
- Unsandboxed child sub-agents that can concurrently mutate shared workspace files.

Kai's architecture has distinct core strengths:
- A strict **Policy Engine** (risk tiers READ < WRITE_LOCAL < WRITE_EXTERNAL < DESTRUCTIVE < FINANCIAL / CREDENTIAL) with taint tracking and provenance.
- A disciplined **Model Tier Doctrine** (L=Ollama, H1=Claude, H2=Gemini) with evidence-based escalation.
- AppContainer kernel isolation and durable vertical jobs (`work.py`, `study`, `blog`, `research`).

Obsidian export is excluded as niche markdown tooling unrelated to runtime stability. For the remaining 7 capabilities, Kai will implement **architecturally superior, lightweight alternatives** that fit Kai's design principles.

---

## Decisions

### D1: Negative Phrases for Skill & Capability Suppression (RT-01)
`SKILL.md` YAML frontmatter and OneBrain `Capability` definitions may declare `negative_phrases: list[str]`. If a user prompt contains any negative phrase (case-insensitive boundary match), the skill/capability score is suppressed to 0.0, preventing false-positive routing without requiring additional model passes.

### D2: Hybrid Loop Stall & Oscillation Circuit Breaker (RT-02)
Replace purely consecutive stall detection (`stall_limit=3`) with a two-stage circuit breaker:
1. **Deterministic Fingerprint (Zero Cost)**: Hash `(tool_name, sorted_args_json)`. If the identical tool call fails twice in a row, or if the last 4 actions oscillate in an `[A, B, A, B]` cycle, the agent loop halts immediately with status `interrupted_stall`.
2. **Local Tier Judge (Only when Ambiguous)**: If tools succeed but the diff of state or produced text is empty for 2 turns, invoke Tier L (Ollama) with a structured boolean prompt: *"Did this step produce forward progress toward the goal?"*. If false, transition to `interrupted_stalled` and yield to the user.

### D3: Stratified Test Lanes with Pytest Markers (RT-03)
Instead of disruptive folder migrations across 333 test files, partition tests using pytest markers:
- `@pytest.mark.fast`: Pure in-memory unit tests and mocks (< 5 seconds total).
- `@pytest.mark.subsystem`: SQLite operations, internal process runners, state machines (< 30 seconds).
- `@pytest.mark.integration`: Real Ollama models, external subprocesses, network mocks.
- `@pytest.mark.live`: Metered external API calls requiring real credentials (`KAI_LIVE_*`).
A dedicated runner script `scripts/test_lane.py` executes targeted lanes for instant TDD developer feedback.

### D4: Two-Tier Context Compaction with Prefix Cache Preservation (RT-04)
When estimated prompt tokens exceed 70% of the active model tier's usable context window:
1. **Level 1 (Tool Eviction - Lossless)**: Large tool result payloads (> 500 tokens) from turns older than 2 steps are evicted from the LLM prompt and replaced with a stable citation stub (`[Tool output cached at ref:X]`). Raw payloads remain in the DB.
2. **Level 2 (Rolling Summary)**: Summarize intermediate dialogue turns using Tier L, keeping the initial system/goal block at the top and the last 3 dialogue turns verbatim.
3. **Prefix Caching**: The static system instructions, tool definitions, and initial goal remain strictly at the top of the prompt to avoid invalidating Claude and Ollama prompt KV caches.

### D5: Event-Sourced Agent Step State Machine in SQLite (RT-05)
Avoid LangGraph graph serialization. Leverage Kai's existing SQLite persistence:
- An append-only table `agent_steps(run_id, step_index, action_json, status, result_json, created_at)`.
- When policy requires human approval (`Risk >= WRITE_EXTERNAL` or tainted write), write the step as `awaiting_approval`, record a pending card on `WorkBoard`, and terminate the execution thread cleanly.
- On user approval, load the execution state from `agent_steps`, execute the approved tool with an attached receipt, and resume the agent loop. The runtime can be killed and restarted at any point without lost progress.

### D6: Scoped Micro-Agent Capabilities (RT-06)
Do not create a separate `agent_profiles` database table. Instead, extend Kai's existing `Capability` and `TaskScope` dataclasses with:
- `allowed_tools: frozenset[str] | None`
- `persona_override: str | None`
- `risk_ceiling: Risk`
When an agent loop runs under a capability/task scope, `ToolRegistry.active_tools()` is filtered to the allowed subset, eliminating hallucinated tool invocations and bounding blast radius.

### D7: Fork-Join Sub-Agent Orchestration with Workspace Isolation (RT-07)
Extend Kai's `decompose` beyond READ-only tools by supporting write-capable child sub-agents under strict isolation:
- Child agents run in isolated scratchpads (`data/scratch/{run_id}/{subtask_id}`) or git worktrees.
- The parent registers a completion barrier in SQLite. When all children reach terminal states (`completed` or `failed`), the barrier releases.
- The parent synthesizes the child outputs, aggregates diffs, and submits a single unified change to the policy engine for review.

---

## Consequences

- Zero new heavy dependencies (no LangGraph, no external graph engines).
- Existing test suites remain backwards-compatible while gaining instant selective test lane execution.
- Agent loops become crash-resilient and immune to runaway retry loops.
- Long-running reasoning workflows no longer suffer from token window blowouts.
- Human-in-the-loop approvals can safely interrupt and resume background agents without leaving dangling async tasks.

## Addendum 2026-11-30: what is actually wired (PRF review fixes)

The 2026-11-30 review (`docs/analysis/ANALYSIS-ui-and-brain-review-2026-11-30.md`, AG-8) found that only the RT-02 circuit breaker
and the tool cache ran in production. After `docs/tasks/TASKS-review-fixes.md` (PRF-20..52):

| Piece | Where it runs now |
|---|---|
| Pinned context + `ContextCompactor` | `AgentLoop.run(pinned=)`; default compactor of `LLMActionModel` and `agent_native`; Cognition passes date, background, conversation, playbook, freshness rule as pinned. |
| Tool-output eviction | Only above 70 % of the tier budget; newest RESULT and ELEMENTS snapshot kept; 220-char preview + `tool_output(ref)` READ tool. |
| `agent_steps` | Main Store table (`runtime_store.py`); the single step log for resumable runs. |
| `AgentRunner` | `services.agent_runner`; chat, browser and desktop review resumes go through `resume(...)` with the review API's `resolved` result (never resolves twice). Routines stay on fixed steps (`Executor.resolve` already ran the step). |
| `AgentScope` | `Ctx.scope`, enforced in `Executor.execute` (allow-list and `risk_ceiling`, denial is an observation); decomposition tool steps get a READ step scope; catalog cards may carry a scope. |
| `BarrierManager` | One barrier per task tree (`TreeRunner`); progress feeds the work board and chat card. |
| `MultiAgentDelegator` + `Scratchpad` | Edit steps in a decomposed plan run in scratchpads; the merged diff becomes ONE review card via the internal `workspace_apply_changes` tool (always reviewed). |
| Run status | `runs.RunStatus` closed set; `interrupted_*` stored as `stalled` with a `reason`. |

A chat answer continued by the runner goes through `Cognition.finish_continued` (the same `_finalize` pass and outcome row as a
fresh answer), and a browser cycle that stops on budget right after a decision still settles the open step (zero-budget resume).
None of this was executed when merged; see `PROGRESS.md`.
