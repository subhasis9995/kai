# TASKS — Technical Blog Writer Track (PBW-Series)

Same protocol as `CLAUDE.md` (`[ ]` todo, `[~]` in progress, `[x]` done; strict TDD; log to `PROGRESS.md`; update `NEXT`).
Specs: `docs/specs/SPEC-blogwriter.md`. Rationale: `docs/decisions/ADR-017-blog-writer-and-agent-tasks.md`.

## Definition of Done for EVERY task here
- Strict TDD: failing test, then code, then green, then `[x]` here, then a `PROGRESS.md` line, then `NEXT`.
- Every model call goes through the gateway (feature `blog`, audit, budgets).
- Web content fenced as untrusted data.
- A new model/tool caller is classified in `tests/test_one_door.py`; a new `status` table in `tests/test_work.py`.
- Zero new ruff findings in touched files.

---

## Phase B0 — Foundations & Skill Definition
- [x] PBW-00 · ADR-017, SPEC-blogwriter, TASKS-blogwriter, CLAUDE.md line.
- [x] PBW-01 · Skill definition `skills/technical-blog-writing/SKILL.md` and `meta.json`.
- [x] PBW-02 · Database schema and store `src/backend/kai/blog/store.py` + tests `tests/test_blog_store.py`.
- [x] PBW-03 · Work-board provider `blog` in `src/backend/kai/work.py` and guard classification in `tests/test_work.py`.

## Phase B1 — Prompts & Scoping
- [x] PBW-04 · Scope & classification `src/backend/kai/blog/scope.py` (topic, type, stack, audience, slug) + tests `tests/test_blog_scope.py`.
- [x] PBW-05 · Pipeline prompts (`src/ai/prompts/blog.scope.md`, `src/ai/prompts/blog.research.md`, `src/ai/prompts/blog.visuals.md`, `src/ai/prompts/blog.code.md`, `src/ai/prompts/blog.writer.md`, `src/ai/prompts/blog.editor.md`).

## Phase B2 — Core Pipeline & Service
- [x] PBW-06 · Blog generation pipeline service `src/backend/kai/blog/service.py` + tests `tests/test_blog_service.py`.
- [x] PBW-07 · Tool `blog_write` in `src/backend/kai/blog/tools.py` + tests `tests/test_blog_tools.py`.

## Phase B3 — Brain Integration & Routing
- [x] PBW-08 · Catalog card `blog_write` in `src/backend/kai/onebrain/catalog.py` with English & Bengali triggers, slash `/blog`.
- [x] PBW-09 · Golden routing set `tests/golden/routing_blog.jsonl` + routing test `tests/test_blog_routing.py`.
- [x] PBW-10 · Classify new modules in `tests/test_one_door.py` and run full test suite.

## Phase B4 — Durability & trackability (review 2026-10-10; reuse the Study job framework, plan in `.claude/plans`)
- [x] PBW-11 · Store state machine: terminal states cannot be left, `mark_interrupted()` at startup, `step`/`stage_done`/`flags` columns, `reopen()`.
- [x] PBW-12 · Service on `StudyLLM` (tier escalation, bad-JSON failure, `Meter` + `cost`), per-stage checkpoint, `resume`/`cancel`, session factory, no `blog_type` override.
- [x] PBW-13 · Work board: `cancel` -> `service.cancel`, `plan_status` checklist, cost (resume lives on `/blog` and the Agent Work tab, not on the board itself); `find_job` exact/unique-prefix only.
- [x] PBW-14 · Chat: job-id regex limited to real prefixes (`job_id_in`); `_blog_shape` follow-up "resume/retry" (revise follow-ups: PBW-18); tool path + note promotion get a chat session.
- [x] PBW-15 · `src/backend/kai/blog/api.py` (list/get/cancel/resume/markdown) wired in `webapp.py`.
- [x] PBW-16 · UI `Blog.tsx` page + Resume button in Todo "Agent Runs".
- [x] PBW-17 · Docs, PROGRESS, guard tests, full suite green.
- [x] PBW-18 · Revise a delivered post: `BlogWriterService.revise` (one `blog.revise` call, same meter/ledger/delivery, a failed or cancelled change leaves the post `ready`), chat "make it shorter" (`is_revise_request` + `revise_target`, only for a post finished in the last 2 h), `POST /api/blog/{id}/revise`, Revise box on `/blog/$postId`.
- [x] PBW-19 · One chat per post: strong-match `blog_write` runs as an agent in the asking chat, tool path uses `current_session`, chat created only with `new_chat=True`; article validation + retry; `blog_*` kinds.
