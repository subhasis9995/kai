# TASKS-research (PR-*): deep research skill + Activity Tasks tab

Spec `docs/specs/SPEC-research.md` (R-*), ADR-018.

- [x] PR-01 Work board history / remove / clear / resume (`work.py`, `work_dismissed`), API, tests
- [x] PR-02 Activity page tabs Approvals | Tasks | Receipts, `TasksTab`, hooks, tests
- [x] PR-03 Generic pause on the work board (`/api/work/{source}/{id}/pause`, row `pause`), WorkCard Pause/Resume
- [x] PR-04 research scope (lens, depth, topic clean) + tests
- [x] PR-05 research store (report, source, note, units) + tests
- [x] PR-06 prompts research.* + engine (plan parse + fallback, unit research, grounding guard, markdown) + tests
- [x] PR-07 service pipeline: plan gate, units, gap, synthesize, review, pause/cancel/resume, budget + tests
- [x] PR-08 follow-ups: ask, deepen + tests
- [x] PR-09 tools, chat intents, started/finished cards, tool registration + tests
- [x] PR-10 HTTP API + work provider (`research`) + tests (`test_work` classification)
- [x] PR-11 skill `skills/deep-research`, catalog card, brain routing, slash, goldens, one-door classification
- [x] PR-12 UI: `/research` list + start, `/research/:id` report page, chat finish card, nav
- [x] PR-13a full suites green (python + vitest + tsc + eslint)
- [!] PR-13b live acceptance: `/research quick overview of X` with the real web and Claude (about USD 0.5-1), then a deep run; needs the user (costs money)

As built: engine `src/backend/kai/research/engine.py`, service `service.py`, tools/chat intents `tools.py`, API `api.py` (+ `/api/research/settings`), store `store.py`, scope `scope.py`; prompts `src/ai/prompts/research.*.md`; skill `skills/deep-research/`; UI `src/ui/src/routes/Research.tsx`, `src/ui/src/features/research/`, Activity > Tasks `src/ui/src/features/work/TasksTab.tsx`. Tests: `tests/test_research_*.py`, `tests/test_work.py`, `src/ui/src/routes/Research.test.tsx`, `src/ui/src/features/work/TasksTab.test.tsx`.
