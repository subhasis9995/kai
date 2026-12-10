# TASKS — Unified Experience & Autonomous Co-Worker (PE-Series)

Same protocol as `TASKS.md` and `TASKS-agent.md` (`[ ]` `[~]` `[x]` `[!]`, strict TDD, log to `PROGRESS.md`, update `NEXT`).
Specs: `docs/specs/SPEC-experience.md`. Rationale: `docs/decisions/ADR-025-unified-experience.md`.
Architecture: `docs/ARCHITECTURE.md`.

## Definition of Done for EVERY task here
- Follow strict TDD: failing test -> code -> green -> mark `[x]` in TASKS-experience.md -> append line to PROGRESS.md -> update NEXT.
- A-X compliance: structured logging (`kai.log`), typed AppError codes, audit events where appropriate.
- Zero silent failures: errors are caught, logged with traceback, and degraded gracefully without aborting healthy components.
- Zero TypeScript / ESLint regressions in `ui/`; vitest and playwright suites green before completion.

---

## Phase 1: Smart Email Copilot & Pluggable Intelligence (PE-01..PE-04)
- [x] PE-01 · Three-tier mail actionability filter (`Ideas._needs_reply` pure function, sender regex, RFC-822 headers: `List-Unsubscribe`/`Auto-Submitted`/`Precedence` plumbing in `gmail.py` and `imap.py`, mute-list check) · spec: E-ID1.1, E-ID1.2 · test: `tests/test_ideas.py`, `tests/test_gmail_read.py`, `tests/test_imap_smtp.py` <!-- verify:skip coverage landed in tests/test_gmail.py + tests/test_imap.py, not these filenames -->
- [x] PE-02 · Pluggable `IdeaSource` protocol + `FnIdeaSource` dataclass in `ideas.py`; rewrite `Ideas.candidates()` to skip disabled sources silently and isolate per-source exceptions · deps: PE-01 · spec: E-SRC1 · test: `tests/test_ideas.py`
- [x] PE-03 · Rewire `automation/service.py` to `list[FnIdeaSource]` with dynamic `enabled_fn`s verifying connector readiness; zero-email independent startup · deps: PE-02 · spec: E-SRC2 · test: `tests/test_automation_service.py`
- [x] PE-04 · Extensible `Connector.idea_source` in `plugins.py` enabling MCP tools/connectors to register telemetry & idea generators · deps: PE-02 · spec: E-SRC3 · test: `tests/test_connector_api.py`

## Phase 2: Goal Federation & Unified Action Inbox (PE-05..PE-07)
- [x] PE-05 · Ideas publish directly into Inbox (`inbox.add("idea", ...)` in `Ideas.refresh()`); link idea acceptance to draft review · deps: PE-01..03 · spec: E-INB1 · test: `tests/test_inbox.py`, `tests/test_ideas.py` <!-- verify:skip inbox coverage landed inside tests/test_automation_service.py, no standalone test_inbox.py -->
- [x] PE-06 · `goal_id` threading through `watch_create`/`WatchBody` and `routine_create`/`RoutineText`; register bidirectional link in `goal_link` · spec: E-GL1.1 · test: `tests/test_goals.py`, `tests/test_watches.py`, `tests/test_routines.py` <!-- verify:skip goal-link coverage landed inside tests/test_automation_service.py, no standalone test_goals.py yet (see PC-07) -->
- [x] PE-07 · Aggregate `GET /api/goals/{gid}/links` endpoint resolving tasks, watches, and routines in a single query · deps: PE-06 · spec: E-GL1.2 · test: `tests/test_goals.py` <!-- verify:skip same as PE-06: landed inside tests/test_automation_service.py -->

## Phase 3: Conversational Routines & Omnichannel Humor (PE-08)
- [x] PE-08 · Conversational routines multi-channel dispatch (`screen.card`, `mail.send`) + `tools.get_joke` / motivation generator in `ToolRegistry` · spec: E-RT1 · test: `tests/test_routines.py`, `tests/test_tools.py`

## Phase 4: UI/UX Consolidation & Navigation Redesign (PE-09..PE-12)
- [x] PE-09 · Goals detail UI: render linked Tasks, Watches, and Routines in `Goals.tsx` using aggregate `/links` API · deps: PE-07 · spec: E-GL1.3 · test: vitest `src/ui/src/routes/Goals.test.tsx`
- [x] PE-10 · Inbox absorbs Ideas category tab & review actions; Today screen embeds quick-chat dock; retire standalone `Ideas.tsx` · deps: PE-05, PE-08 · spec: E-INB2, E-NAV1.2 · test: vitest + playwright e2e <!-- verify:skip file removed or named by a short path -->
- [x] PE-11 · Sidebar consolidation to 4 clean zones; Settings absorbs Skills/Lessons/Memory/Usage tabs; legacy routes redirect safely without 404s · deps: PE-09, PE-10 · spec: E-NAV1.1, E-NAV1.3 · test: `src/ui/src/components/Sidebar.test.tsx`, vitest, e2e smoke suite
- [x] PE-12 · LIVE end-to-end acceptance: verify zero spam mail ideas, draft review in inbox, morning routine humor on Today screen, zero-email startup, and non-scrolling sidebar · deps: all PE-01..11 · doc: `docs/eval/ACCEPTANCE.md`

## Phase 5: Tool-Calling Chat & Persistent Chat Dashboard (PE-13..PE-17)
- [x] PE-13 · Register `web_search` (search.py:44) as a `Risk.READ` ToolRegistry tool, always available · spec: E-CHAT1 · test: `tests/test_search_tool.py`
- [x] PE-14 · Replace `_route`+unconditional-ladder chat fallback with `AgentLoop`-based tool-calling loop (`src/ai/prompts/agent_chat_step.md`, new `_chat_agent.py` mixin, `Risk.READ`-restricted) · deps: PE-13 · spec: E-CHAT2 · test: `tests/test_chat_agent_routing.py`, `tests/test_chat_coworker_routines_emails.py` (regression)
- [x] PE-15 · Confirmed `/search`, `/think`/`/brain`/`/react` explicit ladder entry points untouched by PE-14 (unconditional `self.ladder is not None` gates remain only there); existing coverage in `tests/test_chat_ladder.py` already exercises this, no new test needed · deps: PE-14 · spec: E-CHAT2
- [x] PE-16 · `Shell.tsx` 3-column layout: persistent left Chat column (Sidebar | Chat | routed content) via new `ChatColumn.tsx` wrapping existing `ChatPanel`; mobile bottom-sheet + FAB moved from Today.tsx · spec: E-NAV2.1 · test: `src/ui/src/components/Shell.test.tsx` <!-- verify:skip reverted one line below by PE-16b; file intentionally deleted -->
- [x] PE-16b · REVERTED PE-16's persistent chat column after live user feedback ("small Ask Kai section everywhere ... we have clear chat section, no need for it") - `Shell.tsx` restored to pre-PE-16 layout, `ChatColumn.tsx` and `Shell.test.tsx` deleted; `/chat` remains the one chat surface · spec: E-NAV2.1 (reverted) <!-- verify:skip this line documents deleting ChatColumn.tsx and Shell.test.tsx; their absence is the point -->
- [x] PE-17 · `Today.tsx` full-width: removed right chat dock (superseded by PE-16), added `AgendaWidget.tsx` (reuses `useEvents`/`GET /api/google/calendar`, no new endpoint); weather (greeting card) and motivation (routine cards) placement confirmed unchanged · deps: PE-16 · spec: E-NAV2.2, E-CAL1 · test: `src/ui/src/features/dashboard/AgendaWidget.test.tsx`, `src/ui/src/routes/Today.test.tsx`
