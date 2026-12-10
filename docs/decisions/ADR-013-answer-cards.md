# ADR-013 — Answer cards (dynamic response UI)

Date: 2026-10-08 · Status: accepted (user approved; smart layout on by default) · Track: PV (answer view)
User choice 2026-10-08: **option A** — own catalog inside Kai, A2UI design, plus a `to_a2ui()` exporter (PV-40,
now planned, not optional). Option B (A2UI JSON end to end) rejected: no official React renderer, harder for the
local model. Coverage check: `docs/analysis/ANALYSIS-answer-view-2026-10-08.md`.

## Context
Chat `3017f6466ce8` ("howrah to puri trains"): the reply is one long paragraph, then a `Sources:` block that prints
title and raw URL side by side, wrapped over 10+ lines. Every chat path (answer ladder, `/search`, cognition, plain
stream) returns plain markdown text; `MessageBubble` renders it with `<Markdown>`. Only command replies (`/mail`,
`/calendar`, `/stock` ...) have rich cards (`meta.cards`, `StockReviewCard`). The user wants every reply to pick its
best shape — table, chart, key points, steps, comparison — with citations as small numbered links, never raw URLs.

Google's **A2UI** (Agent-to-User Interface, github.com/google/A2UI) solves the same problem: the agent sends a
declarative JSON description of UI built only from components in a client-owned trusted catalog; the client renders
them natively; nothing is executed. Status today: v0.9.x stable, v1.0 release candidate; official renderers are Lit,
Angular, Flutter; no official React renderer (community `@a2ui-bridge/react` only).

## Decisions
- **D1 Adopt A2UI's model, not its library.** Kai defines `AnswerView` v1: a flat list of blocks, each a type from
  a fixed catalog (AV-2) with plain-data props. Same guarantees as A2UI (trusted catalog, data not code, validated,
  unknown type -> markdown fallback). No Lit/Angular runtime in a React 19 + Tailwind app; no dependency on a
  community bridge. An exporter `to_a2ui()` (PV-40, optional) keeps the door open for external agents.
- **D2 The brain picks the shape, in two steps** (tier doctrine ADR-008 D1):
  1. **Rules, instantly, in `_final`** — every assistant text reply passes through `presenter.present()`: pull
     sources out of the text, turn markdown tables / ordered steps / key-value lines into blocks. Zero model calls.
  2. **L model, in the background** — only when the reply is long (> 600 chars) or has numbers/entities that rules
     could not shape: one local Ollama call with a JSON schema, validated, one retry, else keep step 1. Result is
     patched onto the stored message and pushed as a `message_view` event; the bubble re-renders. Never H1/H2 for
     layout: shape is classification/extraction work. Metered in the usage ledger (feature `present`).
- **D3 The presenter may reshape, never re-say.** Every number, date, price and name in a block must occur in the
  answer text or its tool results (`grounded()` guard); a block that fails is dropped. Charts only from >= 3
  numbers that are already in the answer. No new facts, no new claims.
- **D4 Citations are data, not text.** `meta.sources = [{n, title, url, host}]`. The `Sources:` suffix is no longer
  appended to `content`. Inline `[n]` markers render as small superscript links; the footer is one row of chips
  `1 redbus.in` (hover: full title). A raw URL is never printed; a bare URL in prose shows its host as link text.
- **D5 Streaming stays text.** Deltas stream as today; the final message swaps to the card view. `content` keeps
  plain text (copy, search, memory, caveman, older clients); `meta.view` carries the blocks.
- **D6 All chats, old ones too.** The UI runs the same rules client-side (`viewFromText`) for messages without
  `meta.view`, so history (with legacy `Sources:` blocks) also gets source chips and tables.

- **D7 Shape follows intent, and some replies must NOT become cards.** The presenter first picks a reply *shape*
  (AV-0): `plain` (greeting, short reply, clarifying question, error: normal bubble, no card), `prose` (story,
  essay, letter, poem, explanation the user wants to read: kept whole, reading layout, never chopped into bullets),
  `structured` (facts, data, comparisons, how-to: blocks), `mixed` (prose + one or two blocks, e.g. an explanation
  with a chart). Creative or narrative text is never reshaped; only a title, sections and sources are added.
- **D8 The user's explicit format wins.** "as a table", "chart it", "in points", "tell it as a story", "just text"
  set the shape directly (rules, en + bn), and the model must follow it or fall back to text, never pick another.
  Every card has a "Text / Card" toggle and "Show as..." menu (table, points, chart, text) that re-runs the layout
  for that message only; a choice the user repeats is remembered as a preference (`answer_view_prefs`).
- **D9 Interactive blocks never act on their own.** `actions` and `followups` only send a chat message or open an
  existing app page; anything with a side effect goes through the ToolRegistry + approval as today (ADR-006).

## Consequences
+ One renderer for all replies; command cards (`meta.cards`) keep working beside the view.
+ No latency added to the first paint; the model upgrade arrives a few seconds later.
- One more local model call on long replies (bounded, skippable in settings: `answer_view = rules|smart|off`).
- Catalog changes need a Python schema + TS type + renderer + test each (guard test enforces the three match).
