# SPEC - Digital Brain v2 (DB-*) · PD-series

Goal: make Kai a complete digital brain: perceive, remember (semantic + graph), reason, prioritise, act, learn.
Rationale: `docs/decisions/ADR-011-digital-brain.md`. Findings (DBF-n): `docs/analysis/ANALYSIS-digital-brain-2026-10-07.md`.
Tasks: `docs/tasks/TASKS-digitalbrain.md`. Every external LLM call is logged in the usage ledger; every side effect goes through ToolRegistry + policy.

## 1. Memory foundation (DB-M)
- **DB-M1 Real embeddings** (DBF-1): `MemoryStore` and `MemoryCortex` embed via a pluggable `Embedder` (`embed(text) -> (tag, vec)`); default = Ollama embed role, fallback = `hash_embed`. Tag = `model:dim`. Vectors with different tags are never compared; stale rows re-embed lazily. `meta.degraded=True` when the fallback served.
- **DB-M2 Unified recall** (DBF-2): `brain.recall(query, k, kinds)` merges `MemoryStore.recall` + `MemoryCortex.recall`, dedupes near-duplicates (cos >= 0.9), returns `[{text, source, kind, score, ts}]`. `Cognition`, `_chat_answer` and the `recall_memory` tool use it.
- **DB-M3 Mirror writes** (DBF-2): every `Memorizer` ADD/UPDATE/DELETE mirrors to cortex semantic (supersede on UPDATE, deprecate on DELETE). Chat/run episodes carry entity tags.
- **DB-M4 Decay and importance** (DBF-9): score = sim x confidence x recency_decay x (1 + use_bonus); `use_count`, `last_used` updated on recall; pinned never decays. Half-life per kind is configurable.
- **DB-M5 Working memory**: per-run scratchpad (goal, open questions, decisions, last entities) injected into every Cognition step and cleared at run end; durable only via explicit promote to episodic.
- **DB-M6 Memory hygiene**: export, backup, forget-by-topic (`forget(query)` previews, then deletes with audit), brain health report (counts, stale, contradictions, token cost).

## 2. Graph recall (DB-G)
- **DB-G1 Entity extraction** (DBF-6): L-tier extractor returns `[{name, type, aliases}]` (person, org, project, place, date, file). Output validated; bad JSON twice -> regex fallback. Stored in `cortex_entity` with an alias table (merges existing `alias_of`).
- **DB-G2 Entity linking**: a query/episode links to entities by exact alias, then embedding similarity >= 0.75; ambiguous -> keep top 2 and flag.
- **DB-G3 Graph expansion** (DBF-3): `recall(..., hops=0..2)` pulls triples touching linked entities, ranks by sim x conf x recency x 1/(1+hop). Deterministic, bounded (max 40 triples).
- **DB-G4 Contradiction surfacing**: a recall that finds superseded + current facts returns only the current one, with `history` available on demand (existing `history_of`).

## 3. Perception (DB-P)
- **DB-P1 `observe()`** (DBF-6): one entry `observe(source, kind, text, meta)` normalises mail, chat, browser result, file and transcript into an event: sensitive filter -> episodic write -> entity extraction -> optional goal alignment. Idempotent by `(source, ref)`.
- **DB-P2 Transcripts**: `stt.py` output and imported meeting text go through `observe`; action items extracted (H1) become proposed goal/task cards, never auto-created.
- **DB-P3 Document RAG** (DBF-8): chunk (~500 tokens, overlap 50) + embed PDFs, attachments, mail bodies into `doc_chunk`; `search_docs(query)` tool (Risk.READ) returns cited chunks `{doc, page, text}`; re-index when the content hash changes.

## 4. Reasoning (DB-R)
- **DB-R1 Plan-then-execute**: for long-horizon goals H1 writes a plan, a plan critic reviews it (max 1 revision), then steps run; the plan is stored on the run row and shown in the UI.
- **DB-R2 Confidence escalation**: critic uncertainty > 0.6 or a hallucination flag triggers one tier-up retry (L->H1) before answering; cap 1 per turn; recorded in `meta.escalated`.
- **DB-R3 Role sub-agents**: researcher / coder / reviewer roles as scoped Cognition instances (scoped registry, same Executor), orchestrated only via durable runs. Optional, last.

## 5. Executive function (DB-X)
- **DB-X1 `executive.py`** (DBF-5): `rank() -> [Item]` over goals, tasks, ideas, mail follow-ups, watches. Score = urgency x importance x (1/effort) with documented weights; explanation string per item.
- **DB-X2 Goal decomposition**: H1 splits a goal into milestones and tasks (proposed, the user approves); progress velocity and a stall flag (no progress for N days).
- **DB-X3 Daily/weekly plan**: the morning brief gains "Top 3 today" from `rank()`; weekly review card (done, slipped, learned).
- **DB-X4 Proactive triggers**: deadline within 48 h, goal stalled, important mail unanswered > 24 h -> one card each, deduped by uid, quiet hours respected.
- **DB-X5 Delegation policy**: `choose_worker(task)` picks local loop / Claude delegate / browser / desktop from capabilities + risk; explained in the plan.

## 6. Learning (DB-L)
- **DB-L1 Feedback capture** (DBF-4): `POST /api/feedback {target: answer|run|card, id, signal: up|down|edit|wrong, note}`; stored in `feedback` with run id, tier, tools used. UI controls on chat answers and run results.
- **DB-L2 Outcome memory** (DBF-7): after every run write procedural `(tool/skill, condition, action, outcome, tier)`; success rate per (tool, condition) is queryable and surfaced into planner context when low.
- **DB-L3 Failure replay**: dream replays runs with `down` feedback or failed status; H1 writes "avoid X when Y" rules (procedural, confidence <= 0.7, user-reviewable).
- **DB-L4 Preference model**: learn tone, timing, approval habits from L1/L2 signals into profile suggestions (proposed, never silently applied).
- **DB-L5 Brain evals** (DBF-9): fixed scenario set (recall, entity link, contradiction, ranking, plan quality) run on a schedule and via CLI; results stored; a regression > 5 points raises a card.

## 7. Surfaces and reach (DB-S)
- **DB-S1 Brain dashboard**: UI page with memories (search, edit, pin, delete), entity graph, goal ranking, lessons, feedback stats, health report.
- **DB-S2 Connectors** (DBF-10): Jira, Notion, Slack, GitHub, M365 as ToolRegistry tools with `probe=`; write tools are Risk.WRITE with review. Built per user choice only.
- **DB-S3 Workflow templates**: saved parametrised multi-step routines runnable by the executive and the user; dry-run mode previews side effects before approval.

## Non-goals
External graph DB or vector DB, cloud embeddings, autonomous side effects outside policy, silent personality changes.
