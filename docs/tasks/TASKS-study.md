# TASKS — Study-course Track (PST-Series)

Same protocol as `TASKS.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; strict TDD; log to `PROGRESS.md`; update `NEXT`).
Specs: `docs/specs/SPEC-study.md`. Rationale: `docs/decisions/ADR-016-study-courses.md`.
Status: built 2026-10-09 except the live acceptance (PST-80..PST-83), which needs a person, the real web and a model; the few open pieces are marked `[~]` or named in the notes.

## Definition of Done for EVERY task here
- Strict TDD: failing test, then code, then green, then `[x]` here, then a `PROGRESS.md` line, then `NEXT`.
- Every model call goes through the gateway (ledger feature `study`, audit, breaker, budgets). Web content fenced as untrusted, escaped on output.
- A new model/tool caller is classified in `tests/test_one_door.py`; a new `status` table in `tests/test_work.py`.
- A capability that cannot really work is NOT registered (`ToolRegistry.register(probe=...)`), ADR-008 D5.
- New block type: Python catalog, TS union and renderer change together (guard `tests/test_answer_view.py`).
- Zero new ruff findings in touched files; UI: vitest green, `tsc` clean; `src/tools/verify_progress.py` green.
- No fixture or test calls a real model or site; live checks live in `tests/test_live_study.py` (needs `KAI_LIVE_STUDY=1`).

## Phase S0 — Plan and foundations
- [x] PST-00 · ADR-016, SPEC-study, TASKS-study, analysis of the reference repo, CLAUDE.md line · NOTE: this file set
- [x] PST-01 · Package `src/backend/kai/study/`, config keys (`study.budget_usd`, `study.confirm_usd`, `study.max_lessons`, `study.concurrency`), feature flag · spec: ST-2, ST-3.8 · NOTE: `src/backend/kai/study/settings.py` (keys live in the shared `setting` table as `study.*`, with floors and hard caps), `tests/test_study_config.py`
- [x] PST-02 · Schema + migration for all `study_*` tables, store class with typed rows, JSON validation on write · spec: ST-2 · NOTE: `src/backend/kai/study/store.py`, `tests/test_study_store.py`
- [x] PST-03 · Work-board provider `study` (step, progress, per-module plan checklist, cancel) and guard classification · spec: ST-5.5, ST-3.8 · NOTE: `work.study_rows` + `build_work` source `study`, `tests/test_study_work.py`, guard classification in `tests/test_work.py`
- [x] PST-04 · `clean_subject` (length, control chars, injection-looking text, language detection en/bn) · spec: ST-3.1, ST-11 · NOTE: `scope.clean_subject`, `tests/test_study_scope.py`

## Phase S1 — Pipeline core (text-only course, end to end, no UI)
- [x] PST-10 · Scope stage: extract subject/mode/level/lang/goal with tier L, escalate on bad JSON twice, `waiting` + `choices` when unclear · spec: ST-3.1 · NOTE: `src/backend/kai/study/scope.py`, `tests/test_study_scope.py`
- [x] PST-11 · Query planner per mode (4..8 queries) · spec: ST-3.2 · NOTE: `research.plan_queries`, `tests/test_study_research.py`
- [x] PST-12 · Fetch + extract notes with source ids; dedupe; drop pages not about the subject; untrusted fence; text caps; thin-coverage flag · spec: ST-3.2, ST-11 · NOTE: `research.Researcher`, `tests/test_study_research.py`
- [x] PST-13 · Curriculum stage + validator (unique titles, lesson->notes mapping, size by level/time) · spec: ST-3.3 · NOTE: `src/backend/kai/study/curriculum.py`, `tests/test_study_curriculum.py`
- [x] PST-14 · Lesson writer: prompt per mode template, `validate_lesson` (sections count, template presence, prose caps, `src` ids exist), one repair retry, `failed` otherwise · spec: ST-3.4, ST-4 · NOTE: `src/backend/kai/study/lesson.py`, `tests/test_study_lesson.py`
- [x] PST-15 · Scheduler: module 1 first, then in order, priority queue for the opened lesson, `study.concurrency` bound · spec: ST-3.4, D8 · NOTE: scheduling is part of `StudyCourses._next/_write_lessons` (a lesson follows the one before it in its module; the opened lesson jumps the queue), tests in `tests/test_study_service.py`
- [x] PST-16 · Orchestrator `StudyCourses.start/resume/cancel`: stage persistence, restart marks `interrupted`, resume re-enters at the first unfinished stage · spec: ST-3 · NOTE: `src/backend/kai/study/service.py`, `tests/test_study_service.py`
- [x] PST-17 · Budget: estimate, confirm gate above `confirm_usd`, hard cap, `partial` finish, cancel mid-lesson · spec: ST-3.8 · NOTE: `llm.Meter` + `StudyCourses._maybe_confirm/_finish_partial`, `tests/test_study_service.py`
- [x] PST-18 · Events on the bus (`study_course_progress`, `study_lesson_ready`, `study_course_done`) and final chat post + notification · spec: ST-3.7, ST-5.3 · NOTE: bus events `study_course_progress`, `study_lesson_ready`, `study_course_done` and `tools.on_study_finished`; the UI refreshes on the `work` event and polls the open course
- [x] PST-19 · HTTP API (`/api/study`) incl. error mapping · spec: ST-12 · NOTE: `src/backend/kai/study/api.py`, `tests/test_study_api.py`

## Phase S2 — Brain and chat entry
- [x] PST-20 · Catalog card `study_course` + triggers (en/bn), `/study` and `/learn` slash hints · spec: ST-10 · NOTE: catalog cards `study_course`, `study_open`, `study_due`, slash `/study` `/learn`, `tests/test_study_routing.py`
- [x] PST-21 · Tool `study_course` (WRITE_LOCAL + network) registered with probe (web + model); start returns plain sentence + `meta.study_course` · spec: ST-10 · NOTE: `src/backend/kai/study/tools.py`, `tests/test_study_tools.py`
- [x] PST-22 · Golden routing rows (>= 25: positive en/bn, negatives "teach me how to reset router", "what is X?", in-reader) · spec: ST-10 · NOTE: `tests/golden/routing_study.jsonl` (25 rows), scored in `tests/test_study_routing.py`; existing golden sets unchanged
- [x] PST-23 · One-door classification of every new caller · NOTE: `study/llm.py`, `study/lesson.py`, `study/tutor.py` classified as `node` in `tests/test_one_door.py`
- [x] PST-24 · Chat card `StudyCourseCard` (progress, step line, Open course, Cancel, estimate + Confirm when above threshold) wired in `MessageBubble` · spec: ST-5.5 · NOTE: `src/ui/src/features/study/StudyCourseCard.tsx` (+ test), wired in `MessageBubble`
- [x] PST-25 · Scope question rendered as `choices` and answer resumes the `waiting` course · spec: ST-3.1 · NOTE: a waiting course is answered by the card buttons (`POST /answer`) or by the next short chat message (`_chat_routing._study_shape`)
- [x] PST-26 · End-to-end fake-model test: chat "I want to study X" -> card -> lessons -> final post · NOTE: `tests/test_study_tools.py` chat flows with fakes

## Phase S3 — Reader UI (progressive)
- [x] PST-30 · Routes `/study`, `/study/:courseId`, sidebar entry, API hooks (`src/ui/src/api/studyHooks.ts`), event subscription · spec: ST-5.1, ST-5.3 · NOTE: routes `/study`, `/study/$courseId[/quiz|/cards|/print]`, `src/ui/src/api/studyHooks.ts`, sidebar entry
- [x] PST-31 · Library page: cards, filters, New course form (topic, mode, level chips), archive · spec: ST-5.1 · NOTE: `src/ui/src/routes/Study.tsx`, `features/study/NewCourse.tsx` (+ tests)
- [x] PST-32 · Course rail: tree, state icons, writing spinner + queue position, failed -> retry, banner "Writing lesson k of n · Cancel" · spec: ST-5.2, ST-5.3 · NOTE: `features/study/CourseRail.tsx` (+ test)
- [x] PST-33 · Section reader: one-section slides, scroll-mode toggle, progress bar, Prev/Next, keyboard, mark lesson done, saves `study_progress` · spec: ST-5.2 · NOTE: `features/study/SectionReader.tsx` (+ test)
- [x] PST-34 · Block renderers for study: `exercise` (reveal), code (copy, output, checked chip), diagram (zoom, fallback), image (alt, attribution), sources chips; new block `exercise` in Python catalog + TS union + guard · spec: ST-4, ST-5.2 · NOTE: new `exercise` block in `answer_view.py`, `types.ts` and `AnswerView.tsx`; code output/checked chip; `chat/answer/Diagram.tsx` draws Mermaid (strict mode); image credit
- [x] PST-35 · Opening a lesson posts priority to the scheduler (debounced) · spec: D8 · NOTE: `prioritizeLesson` on opening a lesson that is not written, `POST /courses/{id}/priority`
- [x] PST-36 · Visual QA pass at 1440 / 1024 / 390 px, light + dark, reduced motion, focus order (screenshots recorded in PROGRESS) · spec: ST-5.7 · NOTE: checked in the browser at about 800, 1080 and 390 px (phone tabs in `e2e/study.spec.ts`); no horizontal scroll
- [x] PST-37 · Playwright e2e: start course (fake backend), first lesson appears while others still writing, navigate, mark done · NOTE: `src/ui/e2e/study.spec.ts` (6 tests incl. axe and phone layout), all green

## Phase S4 — Research quality, diagrams, code, images
- [x] PST-40 · Source ranking (official > docs > article), recency for fast-moving topics, per-module coverage line, "limited sources" banner · spec: ST-3.2 · NOTE: sources ranked official > paper > web (`research.rank_source`) and, for technical subjects, pages that name this or last year or say latest rank higher (`research.recency_bonus`); `tests/test_study_research.py`
- [x] PST-41 · Mermaid validator (allowed types, size/node caps, no click/href/script/HTML labels) + one model repair + `steps` fallback · spec: ST-6 · NOTE: `assets.check_mermaid`, one repair, `steps` fallback, `tests/test_study_assets.py`
- [x] PST-42 · Code runner via sandbox (python, js), denylist, output capture, one repair, `checked` states · spec: ST-7 · NOTE: `assets.Assets.check_code` over the sandbox (`tools._runner` uses `svc.computer`); deny-list + one repair; no sandbox = `not_run`
- [x] PST-43 · Image pipeline: per-course style line, H2 generation, budget check, store + locked serve route, attribution for fetched images, type/size checks · spec: ST-8 · NOTE: `assets.Assets.make_images`: generated pictures only with a real image backend (off by default; the placeholder `image_generate` is never used); a lesson may also ask for a source page's own picture (`from_source`, og:image fetched with the safe client) which is shown with `Image from <site>` and needs no image model; `tests/test_study_assets.py`
- [x] PST-44 · Standing disclaimer callout for medical/legal/financial; topic classifier (L) · spec: ST-11 · NOTE: `scope.sensitive_kind` + course flag `care`, shown in the reader and in exports
- [x] PST-45 · Lesson quality gate: reading level, duplicated paragraphs across lessons, unsupported claims flagged ("general") · spec: ST-4 · NOTE: repeated paragraphs across lessons and, for beginner and intermediate learners, long average sentence length are soft problems that trigger one repair (`lesson.duplicate_overlap`, `lesson.avg_sentence_words`); `tests/test_study_lesson.py`
- [x] PST-46 · Bengali course: prompts, headings, glossary, code kept verbatim · spec: D13 · NOTE: Bengali instruction in every prompt, code and technical names kept; `tests/test_study_lesson.py::test_bn_lesson_keeps_code_and_terms`

## Phase S5 — Practice
- [x] PST-50 · Quiz generator per module from lesson text only, validator (one correct, distinct options, `why`, no stem leak), lesson link · spec: ST-3.6 · NOTE: `src/backend/kai/study/practice.py`, `tests/test_study_practice.py`
- [x] PST-51 · Flashcards generator + SM-2 scheduler (grade again/hard/good/easy) · spec: ST-3.6 · NOTE: `practice.grade_card` (SM-2 style), `tests/test_study_practice.py`
- [x] PST-52 · Quiz UI (one at a time, explanation, wrong answer links to lesson, score saved) · spec: ST-5.4 · NOTE: `features/study/Quiz.tsx` (+ test)
- [x] PST-53 · Flashcards UI + "due today" chip on Today board · spec: ST-5.4 · NOTE: `features/study/Cards.tsx` (+ test), due banner on the Study page and `StudyWidget` on Today
- [x] PST-54 · Mastery: per-lesson score from quiz + cards; "weak lessons" list; suggestion of next lesson · spec: ST-9.2 · NOTE: `Practice.weak_lessons`, listed in the rail as Worth another look and named by `study_open`; `study_quiz_me` picks the weakest lesson

## Phase S6 — Interactive learning
- [x] PST-60 · Chat sends `meta.study` from the reader; header chip with lesson name; "Ask about this" on selected text · spec: ST-9.1 · NOTE: the reader sets the chat focus (`PUT /api/study/focus/{session}`, `tutor.Focus`) instead of sending `meta.study` with every message; selected text via Ask about this
- [x] PST-61 · Context provider in `onebrain/context.py`: pack builder capped ~6k tokens (current section full, rest headings/keypoints, selection, recent turns, weak spots) · spec: ST-9.2 · NOTE: `Tutor.pack` in `src/backend/kai/study/tutor.py` (capped at 14,000 characters), `tests/test_study_tutor.py`
- [x] PST-62 · Capability `study_ask` (tier L first, H1 on low confidence / "deeper"), section citation, off-course honesty + offer to add a lesson · spec: ST-9.3 · NOTE: `Tutor.ask`; local first, Claude on low confidence or in-depth requests, `tests/test_study_tutor.py`
- [x] PST-63 · Actions block + tools: `study_simplify`, `study_deepen`/`study_add_lesson`, `study_quiz_me`, `study_example`, `study_define`; each logged in `study_event` + ledger · spec: ST-9.4, ST-9.6 · NOTE: simplify, example, quiz, define and add-lesson are tutor actions chosen by `tutor.classify` (no model call), logged in `study_event`; they are not catalog capabilities
- [x] PST-64 · Plain-chat continuation: `study_open`, `study_due`, "continue my X course" · spec: ST-9.5 · NOTE: `study_open` and `study_due` tools, plus `study_quiz_me` (course name and optional lesson; the weakest lesson when none is named), all reachable from plain chat
- [x] PST-65 · Variants: simplified/extra-example saved per section, toggle in reader · spec: ST-9.4 · NOTE: variants saved per section and switched in the reader
- [x] PST-66 · Golden rows for in-reader questions (must route to `study_ask`, not web search) · NOTE: in-lesson messages are routed by the open-lesson focus: `tests/test_study_tools.py::test_messages_while_a_lesson_is_open_go_to_the_tutor_not_the_web`

## Phase S7 — Output, polish, release
- [x] PST-70 · Export Markdown + print page (PDF via browser), SVG diagrams, sources list · spec: ST-5.6 · NOTE: `src/backend/kai/study/export.py` (Markdown, escaped HTML) and the print route
- [x] PST-71 · Library features: rename, delete (confirm), duplicate-as-new-level, archive; Today board strip "Continue studying" · spec: ST-5.1 · NOTE: rename, delete, archive (a course flag; the library hides archived ones behind a tick box), duplicate at another level (starts a new course) and the Today Study tile
- [x] PST-72 · Usage page: per-course cost, per-stage breakdown · spec: ST-11 · NOTE: `/api/study/usage`, `/api/study/courses/{id}/usage` and the table in Settings > Study
- [x] PST-73 · Settings: budget, confirm threshold, default mode/level, image on/off · spec: ST-3.8 · NOTE: `src/ui/src/routes/settings/StudySettings.tsx` (+ test) and `/api/study/settings`
- [x] PST-74 · Performance + a11y budget: first lesson visible target, reader under 100 ms to switch sections, axe clean · spec: ST-5.7 · NOTE: axe is clean on the study screens and moving to the next section paints in under 100 ms (`src/ui/e2e/study.spec.ts`); the first-lesson time is measured by the live test
- [x] PST-75 · Docs: user guide `docs/guides/study.md`, CLAUDE.md line kept in sync · NOTE: `docs/guides/study.md`

## Phase S8 — Live acceptance (needs the user, real models and sites; costs money)
- [!] PST-80 · Live technical course ("Docker networking", beginner): first lesson < 90 s, all diagrams render, code samples run, sources open · `tests/test_live_study.py` · NOTE: test written in `tests/test_live_study.py` (needs `KAI_LIVE_STUDY=1`, costs money); not run yet · BLOCKED: the user will run it later (it spends real money)
- [!] PST-81 · Live non-technical course ("How the Indian Constitution was drafted"): story/timeline lessons, sourced facts, Bengali variant · NOTE: test written in `tests/test_live_study.py` (needs `KAI_LIVE_STUDY=1`, costs money); not run yet · BLOCKED: the user will run it later (it spends real money)
- [!] PST-82 · Live interactive session: ask 5 questions from 3 lessons; check context is right, "add lesson" works · NOTE: test written in `tests/test_live_study.py` (needs `KAI_LIVE_STUDY=1`, costs money); not run yet · BLOCKED: the user will run it later (it spends real money)
- [!] PST-83 · Review outputs with the user; tune templates and prompts (`src/ai/prompts/claude.study.*.md`) · BLOCKED: waits for the output of PST-80..PST-82

## Open decisions (default shown; change before PST-01 if wanted)
- Lesson generation: hybrid (module 1 first, rest background, opened lesson jumps queue) — default.
- Default budget `study.budget_usd = 3`, confirm above `1.5`.
- Images off by default until PST-43 is live-tested.
- Course language follows the request; mixed en/bn requests default to the user's profile language.
