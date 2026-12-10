# SPEC — Answer view (AV-*)

Rationale: `docs/decisions/ADR-013-answer-cards.md`. Tasks: `docs/tasks/TASKS-answerview.md`.

## AV-0 Reply shapes (picked before any block)
| shape | when | rendering |
|---|---|---|
| `plain` | < 200 chars, greeting/thanks, clarifying question, error, approval prompt | normal bubble, sources chips only if any |
| `prose` | story, essay, letter, poem, speech, long explanation; or user asked "story / explain / write" | reading card: optional title, serif body, section headings, drop cap off, sources row; text is never split into blocks |
| `structured` | facts, data, lists of things, comparisons, steps, numbers | blocks (AV-2) |
| `mixed` | explanation that also carries data | prose blocks interleaved with <= 3 data blocks |
| `status` | run progress or result that has a dedicated card (`browser_run`, `stock_review`, `delegate_job`, `work`, `review_id`, `cards`, kinds `task`/`tasklist`/`proposal`/`ask_location`) | text stays a plain line above the existing card; no view is built (dedicated card wins) |
Coverage of all reply scenarios: `docs/analysis/ANALYSIS-answer-view-2026-10-08.md` (36 rows, 126 real replies).
Order of decision: (1) explicit user format phrase (en + bn: "table", "chart/graph", "points/bullets", "steps",
"compare", "story", "just text", "tabil", "golpo", ...) -> forced; (2) saved preference for this kind of question;
(3) rules on the answer text; (4) L model (smart mode). Command replies with `meta.cards` keep their cards; the
view wraps around them.

## AV-1 Message shape
```jsonc
// chat message meta (assistant, kind text|search)
"sources": [{"n": 1, "title": "Howrah to Puri Trains", "url": "https://...", "host": "redbus.in"}],
"view": {
  "v": 1,
  "by": "rules" | "local",          // who shaped it
  "blocks": [ { "type": "headline", ... }, { "type": "table", ... } ]
}
```
`content` = plain answer text WITHOUT the `Sources:` block (inline `[n]` markers kept).
Max 24 blocks (UI shows 8, rest behind Show more); max 2 charts; a block over its size limit is truncated, never rejected whole.

## AV-2 Catalog v1 (the only allowed block types)
| type | props | use when |
|---|---|---|
| `headline` | `text`, `value?`, `unit?`, `as_of?`, `cite?: int[]` | there is one direct answer (a price, a yes/no, a count) |
| `keypoints` | `items: [{text, icon?, cite?}]` 2..6 | several independent facts |
| `table` | `columns: str[]`, `rows: (str|num)[][]` <= 20, `caption?`, `highlight_col?` | >= 2 items sharing >= 2 attributes (trains, plans, prices) |
| `chart` | `kind: bar|line|donut`, `labels: str[]`, `series: [{name, values: num[]}]`, `unit?`, `caption?` | >= 3 numbers on one axis (trend, share, ranking) |
| `stats` | `items: [{label, value, delta?, tone?: good|bad|neutral}]` 2..4 | a few headline metrics |
| `steps` | `items: [{title, detail?}]` 2..10 | how-to, itinerary, process |
| `compare` | `options: [{name, pros: str[], cons: str[], verdict?}]` 2..3 | "X vs Y", choices |
| `list` | `items: [{title, subtitle?, meta?, url?, open?: "/app/...", badge?, tone?: good|bad|warn|neutral, cite?}]` <= 12 | named things to pick from (places, products, repos, emails by urgency) |
| `callout` | `tone: info|warn|tip|error`, `text` | caveat, warning, "could not verify", failure; `meta.notes` always become an info callout |
| `code` | `lang`, `text`, `filename?` | code/commands; copy button; > 40 lines collapsed |
| `choices` | `question?`, `items: str[]` 2..6 | a clarifying question with options; clicking sends the option as the user's reply |
| `markdown` | `text` | everything else; also the fallback |
| `followups` | `items: str[]` <= 3 | next questions; clicking sends it as a message |
| `prose` | `title?`, `sections: [{heading?, text}]` | stories, essays, letters, long explanations (markdown inside, sanitised) |
| `timeline` | `items: [{date, title, detail?, cite?}]` 2..15 | dated events, history, news over time |
| `checklist` | `items: [{text, done?}]` | packing lists, to-dos, requirements (tick is local UI only; "Add to my tasks" is an `actions` item) |
| `quote` | `text`, `who?`, `cite?` | a quoted line from a source |
| `image` | `src` (own `/api/...` or a source image URL already fetched), `alt`, `caption?` | generated image (H2) or article image; never a model-invented URL |
| `place` | `name`, `address?`, `maps_url` | locations; opens maps in the browser, no embedded map |
| `math` | `tex` | formulas; rendered by KaTeX (new UI dependency, PV-16) or shown as code if absent |
| `diagram` | `mermaid` | flows, org charts; rendered as code until PV-17 adds a renderer |
| `actions` | `items: [{label, send?: str, open?: "/app/..."}]` <= 3 | "Add to tasks", "Set reminder": sends a chat message or opens a page, never runs a tool itself |
Icons are names from a fixed list (`train, clock, money, calendar, place, warn, check, info, star, link`).
Unknown type, bad props, or failed grounding -> block becomes `markdown` of the original text slice, or is dropped.

## AV-3 Presenter (backend, `src/kai/presenter.py`)
- `extract_sources(text) -> (clean_text, sources)` — handles `Sources:\n[n] title - url`, `[n] title (url)`,
  `Source: url`, markdown links `[t](url)`, bare URLs. Dedupes by URL, renumbers inline `[n]`. `host` = hostname minus `www.`.
- `rules_view(text, sources) -> View` — markdown table -> `table`; `1.`/`Step` lists -> `steps`; 3+ short bullets ->
  `keypoints`; first sentence with a number/currency answering the question -> `headline`; fenced code -> `code`;
  rest -> `markdown`. Pure function, no I/O.
- `series_chart(items)` (rules): 3+ list items 'label: number' with one unit -> line chart (years/months) or bar chart.
- `smart_view(question, text, sources, tool_results) -> View | None` — L model, prompt `prompts/present.md`,
  JSON-schema output, `validate()` then `grounded()`; one retry with the validation error; None on failure.
- The smart view replaces the rules view only if it adds a rich block type (chart, stats, compare, timeline, list, choices, checklist, followups, table, steps, place) that the rules view lacks, and still shows >= 75% of the answer's words.
- `grounded(block, corpus)` — every number (normalised: commas, ₹/$/%, Bengali digits) must occur in `corpus` (answer text + tool results). Charts need >= 3 grounded values.
- Hook: `_final()` for assistant `text|search` messages >= 1 line: sources + rules view synchronously; if
  `answer_view == smart` and the reply qualifies (> 600 chars, or >= 4 numbers, or a list-shaped question),
  schedule `smart_view` as a background task -> `store.update_chat_meta(mid, view=...)` -> event
  `{"type": "message_view", "id": mid, "view": ...}`. Ledger feature `present`.
- Ladder, `/search`, cognition and `_stream_reply` stop appending `Sources:` to content and pass `sources` in meta.
  Cognition's answer guard source line becomes a `sources` entry.

## AV-4 Renderer (UI, `ui/src/features/chat/answer/`)
- `AnswerView.tsx` maps each block to a component; unknown -> `MarkdownBlock`. Data only; links via the same
  `http(s)` / same-origin allow-list as `lib/markdown.tsx`.
- `Cite.tsx` — inline `[n]` in any text -> superscript chip (`¹`) linking to `sources[n].url`, title on hover.
- `SourcesRow.tsx` — "Sources" + chips `① redbus.in`; > 4 collapse to "+3 more"; never shows a URL string.
- `Chart.tsx` — inline SVG bar/line/donut, theme tokens, labelled axis, values on hover/focus, no chart library.
- `TableBlock` — sticky header, zebra rows, horizontal scroll inside the card at 375 px, numeric columns right-aligned.
- `viewFromText(content)` — TS port of `extract_sources` + table/steps rules for messages without `meta.view`.
- Bubble: assistant replies with a view render as a card (full width up to 720 px, header row = tier + freshness
  chips, footer = sources + actions). Copy copies clean text + `Sources:` as markdown links.
- Event `message_view` updates the cached message in place (react-query), with a 150 ms fade.

## AV-4b Edge cases (each needs a test)
- Bengali / mixed-language text: rules and grounding handle Bengali digits and words; layout never translates.
- Terse (caveman) mode: compression runs on `content` before the view is built, so blocks match what is stored.
- Streaming stopped mid-way: partial message gets `plain`/`prose` only, no smart view.
- Model returns junk or Ollama is down: rules view stays; no error shown to the user.
- Long prose with more than 4 sections: first 4 open, rest collapsed under "Show more".
- `meta.notes` are no longer appended to `content` as an italic line; they render as a callout.
- Very long tables (> 20 rows) or wide (> 6 cols): first 20 rows + "Show all" inside the card; horizontal scroll.
- Charts: mixed units or < 3 points -> table instead; dates on x-axis sorted; negative values allowed.
- Copy: copies clean text + sources as markdown links; a table copies as a markdown table.
- Voice / read aloud: reads `content`, not the blocks.
- Search and memory keep using `content`.

## AV-5 Quality bars
- No raw URL text anywhere in an assistant bubble (e2e checks `textContent` for `https?://`).
- Layout call adds 0 ms to first paint; smart view p95 < 6 s on the local model; skipped when Ollama is down.
- Accessibility: chart has a text table fallback (`<details>`), chips are links with accessible names
  ("Source 1: Howrah to Puri Trains, redbus.in").
- Guard test: Python catalog, TS `AnswerBlock` union and renderer switch list the same types.
