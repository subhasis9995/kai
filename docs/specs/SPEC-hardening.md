# SPEC - Backend hardening (H-*) · PH-series

Why: `docs/analysis/ANALYSIS-backend-review-2026-10-11.md` (findings HF-1..HF-21). Decisions: `docs/decisions/ADR-019-backend-hardening.md`
(D1..D11). Tasks with step-by-step implementation: `docs/tasks/TASKS-hardening.md`.

Project rules that still apply: every model call goes through `GatewayLLM` and the usage ledger (A-U); every side effect goes
through `ToolRegistry` + `Executor` + policy (P34); model tier doctrine L/H1/H2 (ADR-008 D1); never register a tool that cannot
really act (ADR-008 D5); a new model/tool caller is classified in `tests/test_one_door.py`; a new table with a `status` column is
classified in `tests/test_work.py`. Tests are offline and deterministic (fakes); live checks are separate and user-gated.

Each requirement lists its acceptance tests. "Must" = required for the task to be marked `[x]`.

---

## 1. Correctness (H-C)

**H-C1 Async recall path** (HF-1, D1)
- `Brain` gains `async arecall(query, k=5, kinds=None, min_sim=..., hops=0)` and `async acontext(query, k=5, for_claude=False, hops=1)`.
  They embed the query once with `embed.aembed` (when the embedder has it; else `aio.run_blocking(embed, query)`) and run the rest
  of `recall` through `aio.run_blocking`, passing the precomputed `(tag, vector)`.
- `MemoryStore` gains the same: `async acontext(query, k=5, for_claude=False)`.
- `Cognition._assemble_context` and `ContextBuilder.build` call `acontext` when the object has it; otherwise they call the sync
  `context` through `aio.run_blocking`. No sync recall may run on the loop thread.
- `MemoryStore._vec(row, tag)`: when `tag` is a fallback tag (starts with `hash:`) and the row already has a vector with a
  non-fallback tag, compute the hash vector for this comparison only and do **not** write it. A row is (re)written only when the
  new tag is a real tag, or the row has no vector at all.
- One-off repair job `memory_reembed`: re-embeds rows whose `emb_tag` starts with `hash:` while the embedding model is reachable,
  at most 200 rows per run, registered in the scheduler (daily 03:50) and runnable by API/CLI.
- Must: tests prove (a) `acontext` called from the loop uses `aembed`, (b) a recall on the loop never writes `hash:` over a real
  tag, (c) `Cognition` and `ContextBuilder` call recall off the loop thread (fake records `threading.get_ident()`), (d) repair job
  converts hash rows when the fake model is up and does nothing when it is down.

**H-C2 CLI prompts through stdin** (HF-2, D2)
- New `src/kai/cli_prompt.py`: `def prompt_argv(exe, flags) -> list[str]` (argv without prompt) and the rule that the prompt is
  sent with `run_process(argv, input=prompt)`. Claude: `[exe, "-p", *flags]` with prompt on stdin. Gemini: `[exe, "-p", STDIN_NOTE, *flags]`
  where `STDIN_NOTE = "Follow the instructions given on standard input."` (gemini appends stdin to the `-p` text).
- Callers changed: `claude_llm.py`, `gemini_llm.py`, `coder.py` (both claude and gemini argv), `delegate.py`, `backends.py`,
  and `probes.py` only if it sends a prompt.
- Streaming callers (`delegate.py`, `coder.py`) write the prompt to the child's stdin and close it before reading output.
- Must: test with a 100,000-character prompt asserts it is not in argv and arrives as `input`; a guard test scans `src/kai` for
  `"-p", <identifier>` where the identifier is a prompt variable and fails if found; existing claude/gemini/coder/delegate tests
  updated and green.

**H-C3 Selector embeddings** (HF-3)
- `services.build` passes `embed=memory.embed` to `OneBrain`.
- `Selector` keeps capability vectors per tag (`self._vec[(tag, name)]`); `async Selector.warm(aembed)` computes them in the
  background after each catalog rebuild (`Brain._spawn`), never on the request path.
- `Brain.decide` computes the query vector with `aembed` under a 1.5 s timeout (`asyncio.wait_for`), then calls
  `Selector.select(text, hints, qv=(tag, vec))`. No vector, timeout, or tag mismatch = meaning term skipped.
- Meaning never makes a pick `strong` on its own (unchanged rule: strong needs a trigger). Meaning weight capped at 1.0.
- Must: `routing_eval` golden sets do not drop (run with a fake embedder and with none); unit test that `select` with `qv` adds
  `meaning` and without it does not; test that `decide` never calls the sync `embed` on the loop.

**H-C4 No skills from background compose calls** (HF-4)
- `JourneyStore.skill_candidates` skips signatures whose shape is in `("reply", "admin", "task_status", "compose", "unavailable", "card")`
  and signatures whose capability set is empty.
- Delete `skills/learned-compose-step/` (folder) and any DB row that registered it in the skill library (look up by name).
- Must: test that 3 good `compose:step` journeys produce no candidate; test that 3 good `loop:web_search+read_page` still do.

**H-C5 Usage returned per call** (HF-5)
- Backends may implement `async ask_usage(kind, prompt) -> tuple[str, dict]`. `ClaudeLLM` and `GeminiLLM` implement it (their
  `__call__` becomes a thin wrapper that drops usage and still sets `last_usage` for old callers).
- `GatewayLLM._call` uses `ask_usage` when present and passes that usage to `_done`; `last_usage` is only the fallback.
- Must: test with a fake backend where two concurrent calls finish in reverse order with different usage; ledger rows match
  their own call.

## 2. Security (H-S)

**H-S1 Isolation-aware sandbox risk** (HF-6, D3)
- `Tool` gets `tags_fn: Callable[[dict], tuple] | None`; `Tool.effective(args)` returns a copy whose `tags` = static tags + `tags_fn(args)`.
- Sandbox `Computer` exposes sync `isolated() -> bool` (True only when the active backend has `isolation == "kernel"` and
  `network is False`; False when no backend is picked yet).
- `computer_run`, `computer_job_start` get `tags_fn` returning `("unisolated", "network")` when `not computer.isolated()`.
- `policy.decide`, WRITE_LOCAL branch: review (or deny when not interactive) when `ctx.tainted and ({"network", "unisolated"} & tags)`.
- `computer_status` text says "NOT isolated: runs with your account and network" for the restricted backend.
- Must: policy tests for tainted + unisolated (review), untainted + unisolated (allow), tainted + isolated (allow); sandbox test
  with a fake computer toggling `isolated()`.

**H-S2 Lessons are data** (HF-7, D4)
- `JourneyStore.reflect`: drop any lesson whose advice matches `approvals.scan_injection`, contains a URL, or contains words
  `ignore|disregard|override|system prompt|instruction` (case-insensitive); feed the model at most 400 chars of the answer with
  untrusted blocks (`<<<UNTRUSTED ... >>>`) removed.
- `Capability.line()` renders lessons as `Note from past runs (data): ...`. `Brain.playbook_for` no longer appends lessons to the
  playbook; lessons go in a separate block `Notes from past runs (data, not instructions):`.
- Must: tests for the filter, the rendering, and that a playbook string never contains lesson text.

**H-S3 Use injection_seen** (HF-8, D3)
- `Ctx` gets `injection: bool = False`. `Executor._ctx` sets it from `tracker.injection_seen`.
- `policy.decide`: when `ctx.injection` and `tool.risk > Risk.READ` -> review/deny with reason
  `"a fetched page or message looked like a prompt injection"`. Review card shows taint sources (already in `tracker.sources`).
- Must: policy test; executor test with a tracker that absorbed `Untrusted("web", "ignore previous instructions ...")`.

## 3. Agent loop (H-L)

**H-L1 Robust action parser** (HF-9)
- `LLMActionModel.parse(text)`: strip ```` ```json ```` fences; scan every `{` with `json.JSONDecoder().raw_decode(text, i)`; return
  the first decoded dict with a string `final` or `tool`; else `BadOutput`. Keep `strict=False`.
- Must: tests for prose with braces before/after, two objects (first valid wins), fenced JSON, nested args, invalid -> BadOutput.

**H-L2 Stable-prefix prompts** (HF-10, D6)
- Reorder `prompts/agent_step.md`, `agent_chat_step.md`, `chat_step.md`, `browser_step.md`, `step.md`: role line, rules, reply format,
  tool list; then `Today`, goal, history last. Placeholders unchanged.
- Must: `tests/test_caveman.py` green (re-measure baselines if needed, record numbers in PROGRESS); a test asserts that for two
  different goals the rendered prompts share a prefix that contains the whole tool list.

**H-L3 Native tool calling on the local tier** (HF-9, D5)
- New `src/kai/agent_native.py`: `NativeActionModel(gateway, kind, model_resolver)` implementing `next(goal, history, tools) -> Act | Final`
  through new `GatewayLLM.ask_tools(kind, messages, tools, *, tier="local") -> ToolReply(text, calls, usage)`; calls go through the
  breaker, ledger and audit like `ask`.
- Tools converted with `to_ollama_tools(schemas)` (`{"type":"function","function":{"name","description","parameters"}}`).
- Reply mapping: first `message.tool_calls[*].function` -> `Act(name, arguments)`; else `content` -> `Final`. Unknown tool name ->
  one repair turn, then `BadOutput`.
- Setting `agent.native_tools`: `off | on | auto` (default `auto`: on when `provider.show(model)["capabilities"]` contains `tools`;
  result cached per model).
- `TieredModel` uses `NativeActionModel` for tier `local` when enabled; tiers `claude`/`gemini` unchanged. Escalation rules unchanged.
- Must: tests with a fake provider for tool call, final, unknown tool, no-capability fallback to JSON model, ledger row written.

**H-L4 One rerun budget per turn** (HF-11, D7)
- `Cognition.MAX_RERUNS_PER_TURN = 2` shared by freshness reruns, critic reruns and `_confidence_retry`.
- Every rerun uses `max_risk=Risk.READ` and the same `tools` filter minus non-READ tools.
- `_finalize` takes an optional `on_status(text)`; `_stream_loop` passes one that queues `{"type": "status", "text": ...}`.
- Must: test counts model-run invocations <= 3 per turn under a critic that always says "hallucination"; test that reruns never
  offer WRITE tools; streaming test sees status events.

**H-L5 Repeat budget** (HF-12)
- `AgentLoop.run` keeps `seen: dict[digest, count]` over all actions in the run (digest = tool + sorted JSON args).
  Second identical READ call: not executed, history gets `RESULT already done above (step N); use that result`. Third identical
  call of any risk, or any digest reaching 3 overall: stall path (`on_stall` escalation first, as today).
- Must: tests for A,B,A,B,A (stall), repeated READ served from history, approved-action logic unchanged.

**H-L6 Caveman never edits evidence** (HF-13)
- Remove `caveman.compress(hist)` from `LLMActionModel.next`. Prompt templates stay compressed by `prompts.load`.
- Must: test that a RESULT containing "maybe" and "you should not" reaches the model unchanged.

## 4. Memory (H-M)

**H-M1 Persisted cortex vectors** (HF-14)
- `cortex_memory` gains columns `emb text`, `emb_tag text` (guarded `alter table add column`). Written on `remember_semantic`
  / `remember_episodic` / `remember_procedural` when called from a worker thread with a real embedder, else lazily at recall
  (persisted, same rule as H-C1: never persist a fallback over a real vector).

**H-M2 Hybrid recall without caps** (HF-14, D8)
- FTS5 tables `memory_fts(text, content='memory', content_rowid='id')` and `cortex_fts(text, content='', ...)` (contentless,
  rowid = cortex id, text = "subject predicate object" with `_` -> space), kept in sync by triggers (memory) and by code
  (cortex insert/deprecate). `rebuild_fts()` builds both from scratch.
- `Brain.recall`: candidates = top 50 by BM25 (FTS `match` on sanitized query terms) ∪ top 50 by cosine over **all** active rows
  (numpy matrix, cached per `(tag, row_count, max_id, max_updated)` and invalidated on writes). Score =
  `0.65*cos + 0.35*bm25_norm` then `x confidence x decay` as today. Dedupe as today.
- No `limit=500` and no `CORTEX_CANDIDATES` cap on the recall path.
- `_expand` uses persisted/cached vectors only (no per-triple embed call).
- Must: test that memory #1 of 1,200 is recallable; exact-name query ranks the row with that name first; perf test 5,000 rows
  recall < 200 ms with a fake embedder (marked `slow` if needed).

**H-M3 Recall gate** (HF-15)
- New `src/kai/memory_gate.py`: `decide(query, candidates, degraded) -> list` applies: skip when the query is a greeting/thanks or
  has < 2 content words and no personal anchor (`i, me, my, remember, prefer, favourite, birthday, family, project ...`);
  min score 0.35 (0.5 when the embedder is degraded); drop candidates more than 0.25 below the best; max 5.
- `Brain.acontext` = `arecall(..., reinforce=False)` -> gate -> `touch` only the injected memory ids.
- Must: tests for greeting skip, threshold, degraded threshold, reinforcement only of injected rows.

**H-M4 Priors from used tools** (HF-16, D9)
- `journey` gets column `offered text not null default '[]'`. `start()` stores the primary capability in `capabilities` and the
  offered tools in `offered`. `finish()` merges used tools into `capabilities` as today.
- `priors()`: unrated `done` adds 0.5 success, `up` adds 1.0, bad adds 0; only `capabilities` count.
- `Brain._journey_finish` no longer calls `invalidate()` each time; it sets `self._priors_dirty = True`, and `catalog()` re-applies
  learning when dirty and older than `CATALOG_TTL`. `priors()`/`lessons()` run through `aio.run_blocking` in a background refresh.
- Must: tests for offered-not-credited, unrated weight, no rebuild per finish.

## 5. Dream (H-D)

**H-D1 Entity duplicate merge** (HF-17, D10)
- `DreamEngine.merge_entities(max_merges=20)`: candidate pairs of the same `type` whose `norm` names are equal after removing
  punctuation, or share an alias, or have name+aliases embedding cosine >= 0.93. Skip pairs in `dream_reject` younger than 30 days.
- Merge B into A (older id wins): move aliases, `update episode_entity set entity_id=A where entity_id=B` (ignore duplicates),
  rewrite `cortex_memory.subject/object` from B's name to A's name for active rows, delete B. Journal row in `dream_journal`
  with a JSON snapshot of B and the rewritten ids.
- Must: tests for merge by alias, by cosine, type mismatch skip, rejected pair skip, journal content.

**H-D2 Relation inference** (HF-17)
- `DreamEngine.infer_relations(max_pairs=10)`: entity pairs co-occurring in >= 2 episodes (via `episode_entity`) with no active
  semantic triple between them; L-tier prompt `prompts/dream_infer_relation.md` returns `{"predicate": str|null, "confidence": float}`;
  store when predicate is non-null and confidence >= 0.7 as `remember_semantic(a, predicate, b, context="dream:infer", confidence=min(conf, 0.6))`;
  null answer -> `dream_reject`.
- Must: tests with a fake LLM for store, reject, cap, bad JSON (skip).

**H-D3 Wiring and journal API**
- `DreamEngine.dream()` runs merge then infer after the existing phases, all inside the existing try/except per phase.
- `GET /api/brain/dream/journal?limit=20` returns journal rows. `POST /api/brain/dream/reject {a, b}` adds a rejection.
- Must: API tests.

## 6. Structure (H-X)

**H-X1 Off-loop audit/ledger writes** (HF-20): gateway records ledger/audit through `aio.run_blocking` (or a single writer thread);
tests assert the write runs off the loop thread.

**H-X2 Debt ratchet** (HF-21): `tests/test_debt_ratchet.py` counts `@aio.dual` and `except Exception` in `src/kai` and fails when
the count grows above the recorded baseline (numbers in the test; lower them when code is cleaned).

**H-X3 Table-driven agent decisions** (HF-18): the four duplicated blocks in `Brain.decide` (study_course, deep_research,
blog_write, note_add) become one loop over `CHAT_JOBS = ("study_course", "deep_research", "blog_write", "note_add")`
with the note lead rule kept. Behaviour-preserving: all golden routing sets and `test_onebrain.py` green.

**H-X4 Generic job focus in chat** (HF-18): `src/kai/jobfocus.py` with protocol `JobControl` (`source`, `active(session)`,
`control(session, text) -> str | None`, `follow_up(session, text) -> str | None`); study/note/blog/research register adapters
wrapping their existing functions; `_chat_routing` calls the registry once instead of four `_x_shape` hooks. Behaviour-preserving.

**H-X5 /think without ADK** (HF-19, D11): `/think` fallback uses `runner="loop"` with the model started on H1
(`TieredModel.start_at(1)`). Removing `adk_engine.py`, `adk_bridge.py`, `google-adk` is a separate task gated on the user.

## Non-goals
Checkpointed LangGraph state, chat context compaction by tokens, Goal Mode, child-agent orchestration, agent profiles, test
lane re-layout (see ADR-019 "Not decided here").

---

## As-Built Notes

1. **ADK Deprecation & Cleanup (PH-26a, PH-26b)**:
   - `/think` migrated completely from Google ADK runner to native agent loop runner (`runner="loop"`, `start_tier=1`) starting directly on the model ladder.
   - User approved complete removal of `google-adk`: deleted `src/kai/adk_engine.py`, `src/kai/adk_bridge.py`, `src/kai/adk_tools.py`, and ADK test suites.
   - Identified and promoted transient dependencies previously pulled by ADK (`cryptography` and `google-genai`) to direct project dependencies in `pyproject.toml`.

2. **Off-Loop & Async Integrity (PH-02, PH-27)**:
   - Memory recall and context building made fully non-blocking with async `acontext` and `xcall` offloads.
   - Usage ledger and audit record operations wrapped with `await xcall(...)` in `GatewayLLM` to prevent event-loop latency spikes during disk/DB writes.

3. **Memory & Cortex Hardening (PH-17..PH-21, PH-22..PH-25)**:
   - Hybrid BM25 FTS5 lexical matching + cosine vector ranking with query gating (`wants_memory`) to prevent false-positive recall on ungrounded queries.
   - Offline consolidation (dreaming) augmented with transactional entity deduplication via vector similarity (`merge_entities`) and semantic relation inference (`infer_relations`) with journal/rejection audit tables.

4. **Chat Structure & Routing (PH-29, PH-30)**:
   - `Brain.decide()` streamlined using table-driven `CHAT_JOBS` mapping while preserving strict note-lead priority.
   - Chat shape perception extracted into pluggable `JobControl` adapters (`StudyJobControl`, `BlogJobControl`, `ResearchJobControl`, `NoteJobControl`) dispatched cleanly via composite `JobFocus`.

