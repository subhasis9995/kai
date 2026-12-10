# TASKS - Digital Brain v2 (PD-series)

Same protocol as `TASKS.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; failing test first; log to `PROGRESS.md`; update `NEXT`).
Specs (DB-*): `docs/specs/SPEC-digitalbrain.md`. Decisions: `docs/decisions/ADR-011-digital-brain.md`. Findings (DBF-*): `docs/analysis/ANALYSIS-digital-brain-2026-10-07.md`.
Every external LLM call goes through the usage ledger; every side effect through ToolRegistry + policy. Size: S hours, M 1-2 days, L several days.

## Phase DB0 - Decisions and baseline
- [ ] PD-00 · User signs off ADR-011 D1-D9 (or edits them); mark ADR status APPROVED · needs user · test: none · S
- [x] PD-01 · Baseline: record current memory/cortex/cognition test counts and a recall-quality fixture (20 query/expected pairs incl. synonyms) in `tests/fixtures/brain_recall.json`; the fixture FAILS with hash embeddings on the synonym cases · DBF-1 · S

## Phase DB1 - Memory foundation (do first)
- [x] PD-10 · `Embedder` protocol + Ollama embed implementation + hash fallback + tag `model:dim`; lazy re-embed of stale rows · DB-M1 · deps PD-01 · test: synonym fixture passes with a fake semantic embedder; Ollama down -> fallback + `meta.degraded` · M
- [x] PD-11 · `brain.py` `recall()` merging `MemoryStore` + `MemoryCortex`, dedupe cos >= 0.9; wire `Cognition`, `_chat_answer`, `recall_memory` · DB-M2 · deps PD-10 · test: same fact in both stores returns once; ordering by score · M
- [x] PD-12 · Mirror `Memorizer` ADD/UPDATE/DELETE into cortex semantic (supersede/deprecate) · DB-M3 · deps PD-11 · test: UPDATE leaves one current triple + one superseded · M
- [x] PD-13 · Decay + importance: `use_count`, `last_used`, half-life per kind, pinned exempt (schema migration) · DB-M4 · deps PD-11 · test: old unused fact ranks below fresh one; pinned does not decay · S
- [x] PD-14 · Working memory scratchpad injected into Cognition steps; cleared at run end; explicit promote to episodic · DB-M5 · deps PD-11 · test: decision made in step 2 visible in step 5, gone after run · M
- [x] PD-15 · Hygiene: export, backup hook, `forget(query)` preview+delete with audit, health report endpoint · DB-M6 · deps PD-11 · test: forget previews first, deletes only on confirm, audit row written · M

## Phase DB2 - Learning loop (cheap, high value)
- [x] PD-20 · Feedback capture: `feedback` table, `POST /api/feedback`, schema + generated TS (`test_contract`) · DB-L1 · test: signal stored with run id/tier/tools · S
- [x] PD-21 · UI: thumbs/"wrong" on chat answers and run results (vitest) · DB-L1 · deps PD-20 · test: click posts signal, state shown · S
- [x] PD-22 · Outcome memory: after each run write procedural row incl. tier; `success_rate(tool, condition)`; low rate surfaced in planner context · DB-L2 · deps PD-11 · test: 3 failures of same condition appear in the next plan prompt · M
- [x] PD-23 · Confidence escalation: critic uncertainty > 0.6 / hallucination -> one tier-up retry, cap 1 · DB-R2 · test: fake critic high uncertainty -> second attempt on H1, `meta.escalated` set, no third try · S
- [x] PD-24 · Failure replay in dream: failed / `down` runs -> H1 lessons as procedural (conf <= 0.7), listed for user review · DB-L3 · deps PD-20, PD-22 · test: scripted failed run produces one lesson, idempotent on rerun · M

## Phase DB3 - Smart recall (GraphRAG + documents)
- [x] PD-30 · Entity extractor (L tier, JSON validated, regex fallback) + `cortex_entity` + alias table migrating `alias_of` · DB-G1 · deps PD-10 · test: bad JSON twice -> regex fallback; "Meesho" and "messo" alias merge · M
- [x] PD-31 · Entity linking (alias exact, then embedding >= 0.75, ambiguous flagged) · DB-G2 · deps PD-30 · test: ambiguous name returns top 2 with flag · S
- [x] PD-32 · Graph expansion `recall(hops=0..2)`, max 40 triples, ranked · DB-G3 · deps PD-31, PD-11 · test: 2-hop fact found only when hops=2; bound respected · M
- [x] PD-33 · Contradiction surfacing: current only, `history` on demand · DB-G4 · deps PD-32 · test: superseded fact never in default recall · S
- [x] PD-34 · Document RAG: chunker, `doc_chunk` table, re-index on hash change, `search_docs` tool (Risk.READ, probe) with citations · DB-P3 · deps PD-10 · test: PDF fixture answer cites page; edited file re-indexes; unchanged file does not · L

## Phase DB4 - Executive function
- [x] PD-40 · `executive.py` `rank()` over goals, tasks, ideas, mail follow-ups, watches; documented weights; explanations · DB-X1 · deps PD-00 · test: deterministic order on a fixed fixture; each item has a reason string · M
- [x] PD-41 · "Top 3 today" in morning brief + weekly review card · DB-X3 · deps PD-40 · test: brief contains top 3 from `rank()` · S
- [x] PD-42 · Proactive triggers (deadline < 48 h, stalled goal, unanswered important mail), dedupe by uid, quiet hours · DB-X4 · deps PD-40 · test: one card per trigger, none in quiet hours, none duplicated on rerun · M
- [x] PD-43 · Goal decomposition (H1): proposed milestones/tasks, user approves; velocity + stall flag · DB-X2 · deps PD-40 · test: proposal created, nothing started before approval · M
- [x] PD-44 · Delegation policy `choose_worker(task)` with explanation · DB-X5 · deps PD-40 · test: browser-needing task -> browser; code task -> delegate; unavailable capability skipped · S

## Phase DB5 - Perception
- [x] PD-50 · `observe()` entry: sensitive filter, episodic, entities, optional goal align, idempotent by `(source, ref)` · DB-P1 · deps PD-30 · test: same ref twice writes once; secret text not stored · M
- [x] PD-51 · Route mail, chat, browser results, files through `observe()` · DB-P1 · deps PD-50 · test: each source produces one episode with entity tags · M
- [x] PD-52 · Transcripts via `stt.py` + import; action items extracted as proposed cards · DB-P2 · deps PD-50 · test: transcript fixture yields proposals, no auto-created tasks · M

## Phase DB6 - Reasoning upgrades
- [x] PD-60 · Plan-then-execute with plan critic (max 1 revision), plan stored on run and shown in UI · DB-R1 · deps PD-22 · test: weak plan revised once; steps run only after approval of plan · M
- [x] PD-61 · Role sub-agents (researcher/coder/reviewer) as scoped Cognition via durable runs · DB-R3 · deps PD-60 · test: scoped registry cannot reach out-of-role tools · L · optional

## Phase DB7 - Surfaces, evals
- [x] PD-70 · Brain dashboard page: memories, entity graph, ranking, lessons, feedback stats, health · DB-S1 · deps PD-15, PD-40, PD-24 · test: vitest per panel · L
- [x] PD-71 · Brain evals: scenario set, schedule + CLI, regression card · DB-L5 · deps PD-32, PD-40 · test: injected regression raises one card · M
- [x] PD-72 · Preference model (proposals from feedback/outcomes, never silently applied) · DB-L4 · deps PD-20, PD-22 · test: proposal card created, profile unchanged until accepted · M

## Phase DB8 - Reach (only on user request)
- [ ] PD-80 · Connector choice from user (Jira, Notion, Slack, GitHub, M365) · needs user · S
- [ ] PD-81 · Each chosen connector: ToolRegistry tools with `probe=`, writes Risk.WRITE with review · DB-S2 · deps PD-80 · test: fake server; degrade honestly when unauthorised · M each
- [ ] PD-82 · Workflow templates + dry-run mode · DB-S3 · deps PD-44 · test: dry run performs zero side effects and lists them · L

## Phase DB9 - Verification
- [x] PD-90 · Full Python suite, zero new failures vs baseline (PD-01); ruff clean on touched files · S
- [x] PD-91 · Full UI suite + `test_contract` generated TS current · S
- [ ] PD-92 · Live acceptance with a person: real Ollama embeddings, a week of use, recall quality and feedback loop judged · needs user
- [ ] PD-93 · Commit in reviewable pieces per phase · needs user go-ahead

## Order
PD-00, PD-01 -> DB1 (PD-10..PD-15) -> DB2 (PD-20..PD-24) -> DB3 (PD-30..PD-34) -> DB4 -> DB5 -> DB6 -> DB7 -> DB8 (on request) -> DB9.
First task to pick up: PD-01 (PD-00 can run in parallel; defaults in ADR-011 apply until answered).
