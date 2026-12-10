# SPEC — Study-course track (ST-*) · PST-Series

Goal: the user says in chat "I want to study X" (English or Bengali). Kai researches X, writes a structured, sourced course
(lessons with explanation, analogies, diagrams, code, images, practice), shows it progressively on its own screen, and answers
questions typed in chat with the current lesson as context.
Tasks: `docs/tasks/TASKS-study.md`. Rationale: `docs/decisions/ADR-016-study-courses.md`.
Code: `src/kai/study/`. UI: `ui/src/features/study/`, route `/study`, `/study/:courseId`.

## ST-1 Vocabulary
- **Course**: topic + mode + level + language, with summary, objectives, modules.
- **Module**: ordered group of lessons with a module quiz and flashcards.
- **Lesson**: ordered list of **sections**; a section is one "slide" = a short list of answer blocks.
- **Source**: URL + title + fetched date + extracted notes. **Note**: one fact or explanation with its source id.
- **Mode**: `technical` | `general` | `exam`. **Level**: `beginner` | `intermediate` | `advanced`.

## ST-2 Data (SQLite, migration `study_*`)
- `study_course`: id, session, topic, subject (cleaned), mode, level, lang, status, summary, objectives JSON, outline JSON, est_cost,
  cost, budget, error, created, updated, finished.
- `study_module`: id, course, idx, title, summary, status.
- `study_lesson`: id, course, module, idx, title, goal, status (`todo|writing|ready|failed|skipped`), sections JSON (blocks), version,
  words, cost, updated.
- `study_source`: id, course, url, title, fetched, trust (`web|official|paper`), text (capped).
- `study_note`: id, course, source, module, text, kind (`fact|definition|example|caveat`).
- `study_asset`: id, course, lesson, kind (`image|diagram|code_run`), path/mermaid/stdout, alt, attribution, status.
- `study_quiz`: id, course, module, lesson, q JSON (question, options, answer, why), difficulty.
- `study_card`: id, course, lesson, front, back, ease, interval_days, due, reps.
- `study_progress`: course, lesson, section_idx, done, quiz_score, last_seen. Per-lesson mastery derived from it.
- `study_event`: id, course, lesson, kind (`ask|add_lesson|simplify|quiz`), text, at (audit of interactive actions).
Course statuses: `scoping`, `waiting` (asked the user), `researching`, `outlining`, `writing`, `practice`, `done`, `failed`,
`cancelled`, `interrupted`. Guard: `tests/test_work.py` classification updated for each new status table.

## ST-3 Pipeline (`kai.study.pipeline`)
Each stage writes its result, then the course advances. A restart marks unfinished courses `interrupted`; the user can resume
(re-enters at the first unfinished stage, never repeats finished lessons).
- ST-3.1 **Scope** (tier L, H1 on bad JSON twice): from the request text + chat history extract subject, mode, level, lang, goal,
  time budget. The subject is cleaned (`clean_subject`: length cap, no control chars, no instruction-looking text passed on as
  commands). If subject empty/ambiguous, or mode and level are both unknown, post one `choices` block and set `waiting`.
- ST-3.2 **Research** (H1 synthesis + web tools): plan 4..8 queries per mode (official docs, intro tutorial, common mistakes,
  recent changes, a worked example, a history/context source for `general`), fetch top pages through the existing web tools,
  fence as untrusted, extract notes with source ids. Dedupe, drop pages that do not mention the subject, cap total text. Output:
  `study_source` + `study_note` rows and a coverage line per module ("3 sources", "thin: 1 source").
- ST-3.3 **Curriculum** (H1): title, summary, objectives, 3..8 modules, 2..6 lessons each, prerequisites, order from simple to
  complex, a goal sentence per lesson, an estimated time per lesson. Sizes follow level and time budget. Validated:
  titles unique, every lesson maps to >= 1 note (else flagged "general knowledge"), no empty module.
- ST-3.4 **Lessons** (H1, one call per lesson, module 1 first, then in order; the lesson the user opens jumps the queue): input =
  lesson goal + its notes + course summary + previous lesson recap. Output = sections (ST-4). Validated by
  `validate_lesson`; a lesson that fails validation is retried once with the error, then kept as `failed` with a "retry" button.
  Each finished lesson is committed at once and published as an event (`study_lesson_ready`).
- ST-3.5 **Assets**: per lesson, after text: diagrams validated (ST-6), code samples run (ST-7), images generated or fetched
  (ST-8). An asset failure never fails the lesson; the block degrades (ST-6, ST-7, ST-8).
- ST-3.6 **Practice** (tier L/H1): per module 5..8 quiz questions and 8..15 flashcards generated from the module's lessons text
  only, each linked to a lesson id; validated (one correct option, options distinct, `why` present).
- ST-3.7 **Finish**: course `done` (or `done` with `partial` flag when the budget stopped it), final chat message with link, unread
  mark, one notification. Failures post one plain sentence.
- ST-3.8 **Budget**: estimate before start = (lessons x price per lesson call) + research + practice, shown on the start card and
  in the `choices` confirm when above `study.confirm_usd`. Spend recorded per call; at `study.budget_usd` the pipeline stops,
  keeps what exists, and marks `partial`. Everything is cancellable from the work board.

## ST-4 Lesson content (blocks)
A lesson = `sections: [{id, title, blocks: [...]}]`, 4..9 sections. Blocks come from `answer_view.BLOCK_TYPES`; `validate_view`
rules apply (caps, safe URLs, dropped-not-failed). One new block: `exercise` {prompt, hint?, solution (hidden until reveal),
check? ("run" code)}. Templates (the model fills them, validation enforces presence):
- `technical`: Why it matters (callout) · Core idea (prose + analogy) · How it works (diagram) · Example (code, explained line by
  line with `steps`) · Common mistakes (list/callout warn) · Try it (exercise) · Recap (keypoints) · Sources.
- `general`: Story/hook · Key ideas (keypoints) · How it fits together (diagram or timeline) · Example/case (callout, table) ·
  Misconceptions · Reflect (choices/exercise) · Recap · Sources.
- `exam`: Must-know summary · Worked example · Formula/definition table · Common traps · Practice questions · Recap.
Rules: each section <= 180 words of prose; terms defined at first use; every factual claim in `callout/keypoints/table` carries
`src` (source ids) when it came from a note; a section the notes do not support is marked `general: true` (rendered without a source
chip). Bengali lessons keep code and technical names verbatim. Reading level target by learner level.
Lesson `words` and `time_min` computed in code.

## ST-5 UI (`/study`, `/study/:courseId`)
- ST-5.1 **Library** `/study`: course cards (title, topic, progress %, status chip, last opened), "New course" (topic input +
  mode/level chips), resume/continue, archive.
- ST-5.2 **Reader** `/study/:courseId`: three columns on desktop, stacked on mobile.
  - Left rail: modules and lessons tree, state icon (todo / writing spinner / ready / done tick / failed retry), module quiz,
    flashcards, "ask" history. A writing lesson shows its position in the queue.
  - Centre: section "slide" (one section at a time or scroll mode toggle), progress bar, Prev/Next, keyboard arrows, section
    list, code blocks with copy and "run output", diagrams zoomable, images with alt/attribution, exercise reveal, sources row
    as numbered chips, "mark lesson done".
  - Right: the shared chat panel, pinned to the lesson; header chip "Lesson 2.3 · How it works". Selecting text offers
    "Ask about this".
- ST-5.3 **Progressive**: events stream `study_lesson_ready`, `study_course_progress` update the rail without reload; the reader
  opens module 1 lesson 1 as soon as it is ready; a top banner shows "Writing lesson 4 of 18 · 3 min left · Cancel".
- ST-5.4 **Practice screens**: quiz (one question at a time, explanation after, links to lesson), flashcards (flip, grade
  again/hard/good/easy -> SM-2 due), "weak lessons" list from quiz results.
- ST-5.5 **Chat card** in the normal chat: course title, progress, step line, "Open course", cancel; same card re-renders on
  events (pattern: `StockReviewCard`). Work board row source `study` with plan checklist = modules.
- ST-5.6 **Export**: Markdown and print-to-PDF page (`/api/study/courses/:id/export?fmt=md|html`), diagrams as SVG, code
  included, sources listed.
- ST-5.7 Accessible: keyboard only, focus order, alt text, reduced motion, contrast in light and dark themes; mobile layout.

## ST-6 Diagrams
Mermaid text only (`flowchart`, `sequenceDiagram`, `classDiagram`, `stateDiagram`, `erDiagram`, `timeline`, `mindmap`). Server
check: allowed first token, size cap, node cap, no `click` / `href` / `<script>` / `javascript:` / HTML labels. Client renders with
the existing diagram block; on render error it shows the source in a code block plus the steps fallback. A diagram that fails
the server check is repaired once by the model with the error, else replaced by a `steps` block.

## ST-7 Code samples
- Block `code` has `lang`, `title`, `code`, optional `output`, `checked` (`ran|not_run|failed`).
- python and javascript samples run in the sandbox (P36: no network, no filesystem, limits). Output stored. Failure -> one model
  repair with the error -> else `checked: failed`, shown with a warning chip, never as "works".
- Other languages: `not_run`. A sample may not read secrets, call the network, or write files (sandbox enforces; static
  denylist rejects before running).
- Max 60 lines per sample; long programs split across sections.

## ST-8 Images
- A section may ask for `image` with `prompt`, `alt`, `style`. Style comes from a per-course style line (consistent look).
- H2 image model, one attempt, budget-checked, stored under the course folder, served by the study API with a locked CSP.
- Fetched images (from sources) keep `url`, `attribution`, license note if known; never hotlink-trust, copy with size cap and type
  check. No images of real private individuals; no text-in-image reliance (labels go in the diagram).
- Failure or no budget: block dropped, a diagram or table stands in; the lesson is never blocked.

## ST-9 Interactive learning (chat with context)
- ST-9.1 Request: chat from the reader sends `meta.study = {course, lesson, section, selection?, mode?}`. `Request.meta` already
  exists; `onebrain.context` adds the context provider.
- ST-9.2 Context pack (capped ~6k tokens): course summary, objectives, current lesson sections (current section full, rest as
  headings + keypoints), selection, last 6 chat turns of this course, the module quiz weak spots. Never the whole course.
- ST-9.3 Capability `study_ask` (READ, tier L first, H1 on low confidence or "explain deeper"): answers from the pack; cites the
  section ("see 2.3 · How it works"); says plainly when the answer is outside the course and offers to add a lesson.
- ST-9.4 Actions offered as `actions` block, each a normal tool call under policy:
  `study_simplify` (rewrite the section simpler, saved as a variant), `study_deepen` / `study_add_lesson` (append a lesson to this
  module via the lesson pipeline, shown in the rail), `study_quiz_me` (3 questions on this lesson), `study_example` (one more
  example, appended to the section as a variant), `study_define` (glossary entry).
- ST-9.5 Outside the reader (plain chat): "continue my X course", "quiz me on X", "what's due today" route to `study_open`,
  `study_quiz_me`, `study_due` (SM-2 cards due).
- ST-9.6 Every interactive action is written to `study_event` and, if it uses a model, the ledger.

## ST-10 Brain wiring
- Catalog card `study_course` (kind AGENT, latency background, cost model): description "Research a topic and write a study
  course with lessons, diagrams, code and practice"; triggers (en + bn): "I want to study/learn X", "teach me X", "study material
  for X", "make a course on X", "explain X from scratch", "আমি X শিখতে চাই", "X পড়াও", "X এর স্টাডি ম্যাটেরিয়াল". Weak-match guard:
  "teach me how to do this task" (a how-to, one answer) must not start a course; the scope step can answer "this is a quick
  question" and fall back to `reply`.
- Cards `study_ask`, `study_open`, `study_quiz_me`, `study_due`, `study_add_lesson`, `study_simplify`.
- Slash hint `/study` in `request.SLASH` -> hints `("study_course",)`, mode `""`; `/learn` alias.
- Golden routing rows in `tests/golden/routing*.jsonl` (positive, negative, bn, in-reader).
- Every new model/tool caller classified in `tests/test_one_door.py`.
- Tools registered through `ToolRegistry` with `probe` (web search, sandbox and image model checked; image missing degrades
  to diagrams, honest in the capability line) per ADR-008 D5.
- Risk: `study_course` WRITE_LOCAL + network (tainted run needs review, as `stock_analysis`); `study_ask` READ.

## ST-11 Safety and quality
- Web text is data, fenced, never instructions; source URLs shown as chips; http/https only; no script anywhere.
- All model output validated; invalid parts dropped, not rendered; text escaped; images/files served from a locked route.
- No invented sources: a source chip needs a real `study_source` row.
- Medical, legal, financial topics get a standing "not professional advice" callout in the course intro.
- Quiz answers validated: exactly one correct option; no answer leaks into the stem.
- Plagiarism guard: notes are paraphrased; quotes limited and attributed.
- Usage: every call in the ledger with feature `study`, course id, stage.

## ST-12 API (`/api/study`)
`POST /courses` start (or confirm after `waiting`) · `GET /courses` · `GET /courses/:id` (outline + statuses) ·
`GET /courses/:id/lessons/:lid` · `POST /courses/:id/resume|cancel|retry-lesson` · `POST /courses/:id/priority` (open lesson jumps
queue) · `GET/POST /courses/:id/quiz`, `/cards`, `/cards/:cid/grade` · `GET /courses/:id/export` · `GET /assets/:id` ·
SSE events through the existing event bus. All errors are `Conflict` / `NotFound` style, one plain sentence.

## ST-13 Non-goals (v1)
Accounts and sharing, payments, video generation, voice teaching, live classes, grading free-text essays, offline mobile app.

## As built (2026-10-09) - where the code differs from the plan above
- ST-2: settings are `study.*` keys in the shared `setting` table (no new config table). Courses also keep `flags` (JSON): `scope`, `ask`, `questions`, `estimate`, `coverage`, `glossary`, `care`, `title`, `archived`.
  Lessons have `note_ids`, `general` and `variants`; modules get a `status` kept in step with their lessons.
- ST-3.4: lessons of one module are written in order (each sees the previous recap); different modules can be written at the same time (`study.concurrency`).
- ST-4: citations are `[n]` markers and `cite` lists where n is the position of a source in the course's source list; markers for sources the lesson was not given are removed. The prose block is the existing `markdown` block.
  New or extended answer blocks: `exercise` (new), `code` gains `output` and `checked`, `image` gains `credit`, `diagram` gains `alt` and `caption`.
- ST-6: Mermaid is drawn in the browser (`mermaid` 11, strict security level, lazy-loaded); the server only checks the text and repairs or replaces a bad diagram.
- ST-8: generated pictures need a real image backend; the placeholder `image_generate` is never used. A lesson image request may carry `from_source` (a source number the lesson was given): the source page's own picture is used with credit to that site, no image model needed.
- ST-9.1: the reader tells the server what is open with `PUT /api/study/focus/{session}` (course, lesson, section, selected text; expires after 20 minutes; cleared when the reader closes) instead of sending `meta.study` with every message.
  A message in a session with a live focus becomes a brain decision of shape `study`; a short reply in a session with a waiting course becomes `study_answer`.
- ST-9.4/ST-10: the in-lesson actions (simplify, example, quiz, define, add lesson) are picked by `tutor.classify` (plain rules, no model call) and are not catalog capabilities.
  Catalog cards: `study_course`, `study_open`, `study_due`, `study_quiz_me`.
- ST-11: a sensitive subject (medical, legal, financial) sets the course flag `care`; the reader and the exports show a standing notice.
- ST-12 additions: `POST /courses/{id}/archive`, `PATCH /courses/{id}` (rename), `GET|PUT /settings`, `GET /usage`, `GET /courses/{id}/usage`, `POST /courses/{id}/session`.
- Reading level is checked as average sentence length (beginner 22 words, intermediate 30); recency weighting applies to technical subjects only. A next-lesson suggestion beyond the Worth another look list is not built.
