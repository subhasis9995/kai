# TASKS — Answer-view Track (PV-Series)

Same protocol as `TASKS.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; strict TDD; log to
`PROGRESS.md`; update `NEXT`). Spec: `docs/specs/SPEC-answerview.md` (AV-*). Rationale: `ADR-013-answer-cards.md`.
Trigger: chat `3017f6466ce8` (2026-10-08) — wall of text, sources printed as title + raw URL.

## Definition of Done for EVERY task here
- Strict TDD; layout model calls metered (feature `present`); tier L only; zero new ruff / eslint findings.
- Presenter never adds facts (AV-3 `grounded`). Works at 375 px and in dark mode.

## Tasks
### Sources (biggest visible win first)
- [x] PV-01 · `presenter.extract_sources` (all AV-3 formats, dedupe, renumber) · test: the 3017f6466ce8 text -> 6 sources, clean text has no URL · NOTE: `src/backend/kai/presenter.py extract_sources`; tests/test_presenter.py
- [x] PV-02 · Ladder, `/search`, `_stream_reply`, cognition: `meta.sources`, no `Sources:` suffix in content · deps PV-01 · test: test_chat_runs / ladder fixtures · NOTE: ladder/search/_stream_reply pass meta.sources, notes stay in meta; cognition '(Source: url, fetched ...)' becomes a cited source
- [x] PV-03 · UI `Cite` + `SourcesRow` + `viewFromText` source parsing for old messages · deps PV-01 · test: vitest, no `https://` text rendered · NOTE: `src/ui/src/features/chat/answer/{sources.ts,SourcesRow.tsx}`, `lib/markdown.tsx` (cite chips, autolinks show host); legacy Sources blocks split client-side

### Catalog + rules
- [x] PV-10 · `answer_view.py` catalog schema + `validate()`; TS `AnswerBlock` union; guard test that both match · test: bad props -> markdown fallback · NOTE: `src/backend/kai/answer_view.py`, `ui/.../answer/types.ts`, guard tests/test_answer_view.py; max 24 blocks (8 shown, rest behind Show more) <!-- verify:skip file removed or named by a short path -->
- [x] PV-11 · `rules_view` (table, steps, keypoints, headline, code, markdown) · deps PV-10 · test table of 15 real replies · NOTE: + deterministic `series_chart` (3+ 'label: number' items with one unit -> line/bar chart), lead-ins ending ':' are not headlines
- [x] PV-12 · Hook in `_final` (assistant text/search) -> `meta.view` by `rules` · deps PV-02, PV-11 · NOTE: `_final` for kinds text/search; `meta.shape` only when a view exists or smart may run
- [x] PV-13 · UI `AnswerView` + blocks headline/keypoints/table/steps/callout/code/markdown/list; card bubble layout · deps PV-10 · NOTE: `AnswerView.tsx`, card bubble up to 46rem, Text/Card toggle
- [x] PV-14 · UI `stats`, `compare`, `followups` (click sends message) · deps PV-13 · NOTE: followups/choices/actions use `AnswerSend` context from ChatPanel
- [x] PV-15 · UI `Chart` inline SVG bar/line/donut + `<details>` data table · deps PV-13 · NOTE: `Chart.tsx` SVG; line charts zoom to data range, value labels, Data <details>

- [x] PV-16 · UI `prose` reading layout, `timeline`, `checklist`, `quote`, `image`, `place`, `actions` · deps PV-13 · NOTE: all rendered in AnswerView.tsx
- [ ] PV-17 · `math` (KaTeX) and `diagram` (mermaid) renderers; until then shown as code · deps PV-13 · needs approval for the two new UI dependencies

### Shape and user control
- [x] PV-18 · `pick_shape()` plain/prose/structured/mixed + explicit format phrases (en + bn) · test table of 40 replies incl. stories, greetings, errors · NOTE: `pick_shape`, `forced_format` (en + bn)
- [~] PV-19 · Per-message "Text / Card" toggle + "Show as..." (re-run layout for that message, `POST /api/chat/messages/{id}/view`) and repeat-choice preference · deps PV-13, PV-18 · NOTE: Text/Card toggle + Show as menu + `POST /api/chat/messages/{id}/view` done (also upgrades legacy replies); remembering a repeated choice NOT done
- [x] PV-25 · Coverage gaps from the analysis: `status` shape (dedicated card wins), `choices` block, list `badge/tone/open`, callout `error`, `meta.notes` -> callout (stop appending to content), code `filename` + collapse, long prose collapse · deps PV-13, PV-18 · test: one fixture per row 24-32 of the analysis matrix · NOTE: status shape, choices, list badge/tone/open, callout error, notes->callout, code filename+collapse, long-view collapse
- [x] PV-26 · Replay guard: run `pick_shape` + `rules_view` over every assistant message in a copy of the live DB; every message renders, 0 raw URLs, 0 validation errors · deps PV-25 · NOTE: `src/tools/replay_answer_view.py` over live data/kai.db: 126 messages, 0 problems
- [ ] PV-24 · Edge cases AV-4b (Bengali, terse, stopped stream, Ollama down, long tables, copy, read aloud) · deps PV-12

### Informative answers (chat 4d3a145d2e45: "howrah to puri trains" gave booking advice, no trains)
- [x] PV-27 · Evidence keeps the facts: `tools.focus_excerpt` (question-matching, fact-dense blocks, not the first 2500 chars), 5 pages read (was 3), 2800 chars per source in prompts (was 1200) · tests/test_informative.py
- [x] PV-28 · Prompts ask for specifics: web_answer/answer/expert (direct answer first, one table row per item, only matching items, "-" for unknown, never generic advice, never describe the sources); query_writer keeps names exactly (it had turned Puri into Purulia); the user's own words are always one of the searches
- [x] PV-29 · Answer checks in the ladder: `vague` (list question without list while evidence has facts), `off_route` (both ends of "A to B" named), `table_sane` (<= 12 rows, no duplicate rows, no time past 23:59, no column copied into another) -> one retry with SPECIFIC, then the next tier; follow-up answers get the same check · UI hides all-empty table columns and shows "-" as a dash

### Smart layout (L model)
- [x] PV-20 · `src/ai/prompts/present.md` + `smart_view` (JSON schema, 1 retry) + ledger feature `present` · deps PV-11 · NOTE: src/ai/prompts/present.md (user-facing, not caveman-compressed); smart result kept only if it adds a RICH block over the rules view and covers >= 75% of the answer's words
- [x] PV-21 · `grounded()` guard incl. ₹/$/%, commas, Bengali digits · test: invented number -> block dropped · NOTE: `grounded` numbers only (proper-noun check dropped: too brittle on real answers)
- [x] PV-22 · Background upgrade: store `update_chat_meta`, `message_view` event, UI patch-in-place · deps PV-12, PV-20 · NOTE: `Store.update_chat_meta`, event `message_view` (schemas.EVENTS + gen_types), UI patch in events.ts
- [x] PV-23 · Setting `answer_view = rules|smart|off` (Settings page + identity) · deps PV-22 · NOTE: identity `answer_view` smart|rules|off (default smart, user choice 2026-10-08), Settings > Assistant 'Answer layout'; fixed PUT /api/identity reply missing `colors` (settings page crashed on any save)

### Acceptance
- [ ] PV-30 · e2e: trains question -> table + source chips; stock price -> headline; "X vs Y" -> compare; trend -> chart; no raw URL in any bubble
- [ ] PV-31 · Live (real app, local model): 10 mixed questions, screenshots light/dark/375 px, p95 smart view < 6 s
- [ ] PV-40 · `to_a2ui()` exporter (A2UI v0.9 JSON) for MCP/external agents; user chose option A · deps PV-10
