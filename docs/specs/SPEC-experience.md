# SPEC — Unified Experience & Autonomous Co-Worker (E-*) · PE-Series

Vision: Transform Kai from a scattered 22-tab feature dashboard into an autonomous, proactive AI Co-Worker that works alongside the user. A co-worker motivates, delivers tailored good news and essential intelligence, drafts contextual replies for genuine emails and asks for review, compiles conversational routines with multi-channel delivery (screen/mail), unifies watches and tasks under objectives (goals), and decouples intelligence generation so it thrives with or without email via pluggable connectors and MCP.

Decision record: `docs/decisions/ADR-025-unified-experience.md`.
Tasks: `docs/tasks/TASKS-experience.md`.

---

## 1. Smart Email Copilot & Actionability Triage (E-ID1)
- **E-ID1.1 Deterministic First-Pass Rejection**:
  - `Ideas._needs_reply(thread: dict, mute_list: list[str]) -> bool`: Pure, deterministic helper function.
  - Automatically reject threads where sender local-part matches:
    `^(no-?reply|do-?not-?reply|notifications?|alerts?|updates?|mailer-daemon|bounce|postmaster|support|billing|newsletter|marketing|promo|info|system)@` (case-insensitive).
  - Automatically reject threads carrying automated headers:
    `List-Unsubscribe`, `Precedence: bulk|list`, or `Auto-Submitted: auto-generated|auto-replied`.
  - Automatically reject senders or sender domains present in `ideas.mail_mute` setting (`st.get_setting("ideas.mail_mute", [])`).
  - Reject threads where the last message was sent by the user (`last_from_me=True`).
- **E-ID1.2 Header Plumbing**:
  - `src/kai/google/gmail.py`: `HEADERS` tuple and `parse_message` must parse and return `List-Unsubscribe`, `Auto-Submitted`, and `Precedence` headers.
  - `src/kai/google/imap.py`: parse same RFC-822 header fields into message dictionary.
- **E-ID1.3 Conversational Closure Heuristic**:
  - Reject threads whose snippet indicates conversation closure without questions (e.g. "Thanks!", "Got it, thank you", "Sounds good", "Noted") unless an explicit interrogation mark or pending action prompt is detected.
- **E-ID1.4 Contextual Draft Action Payload**:
  - When an email passes triage, `Ideas._mail` constructs an actionable idea candidate containing:
    - `title`: `f"Draft reply to {sender}: {subject}"`
    - `body`: Contextual snippet explaining why a reply is needed (e.g., questions asked).
    - `kind`: `"mail"`
    - `dedupe`: `f"mail:{thread_id}"`
    - `action`: `{"type": "draft_reply", "thread_id": thread_id, "prompt": f"Draft a concise, professional reply to '{subject}' using context from thread {thread_id}."}`

---

## 2. Decoupled, Pluggable `IdeaSource` Architecture (E-SRC)
- **E-SRC1 Pluggable IdeaSource Protocol**:
  - `IdeaSource` Protocol in `src/kai/automation/ideas.py`:
    - `name: str`
    - `kind: str`
    - `enabled() -> bool`: Returns False if dependencies (e.g. Google OAuth account) are absent.
    - `async fetch() -> Any`: Pulls raw source data safely off-loop.
    - `parse(data: Any) -> list[dict]`: Pure function transforming raw data to idea candidate dictionaries.
  - `FnIdeaSource` adapter dataclass wrapping callable fetchers and pure parse functions.
  - `Ideas.__init__` accepts `sources: list[IdeaSource]`. Hard cutover (single initialization site in `service.py`).
  - `Ideas.candidates()`:
    - Skips disabled sources silently without logging warnings.
    - Isolated error boundary per source: logs `log.warning` with traceback on source failure, while all other healthy sources continue uninterrupted.
- **E-SRC2 Service Layer Connector Independence**:
  - In `src/kai/automation/service.py`, build `FnIdeaSource` instances with dynamic `enabled_fn` lambdas:
    - `mail`: Enabled only when `google is not None and bool(google.mail.account_id())`.
    - `calendar`: Enabled only when `google is not None and bool(google.calendar.account_id())`.
    - `goals`: Enabled always (local SQLite).
    - `watches`: Enabled always (local SQLite).
    - `finance`: Enabled only if `svc.finance is not None` (can be toggled/skipped).
  - Kai starts and operates 100% cleanly when zero email accounts are connected.
- **E-SRC3 Connector & MCP Idea Provider Integration**:
  - `src/kai/plugins.py`: `Connector` gains optional `idea_source: IdeaSource | None`.
  - Connectors registered in `ConnectorRegistry` can register proactive idea generators symmetrically alongside tools.

---

## 3. Unified Inbox & Review Queue (E-INB)
- **E-INB1 Direct Ideas Publication**:
  - *(Superseded 2026-12-02 by ADR-023 / `SPEC-mailboxes.md` MB-5)*: Actionable approvals, mail drafts, browser hand-offs, PDF inputs, and thread asks live in the unified `/api/needs-you` queue behind `/activity` (`Needs you` / `Running` / `History` / `Alerts` tabs). `/inbox` and `/reviews` redirect to `/activity`, and `needs_you` rows are no longer written into the `inbox` table (which holds routine/watch/system alerts only under `Activity > Alerts`).
- **E-INB2 Ideas Screen Deprecation**:
  - Retire `/ideas` standalone route; redirect `/ideas` to `/today`.
  - Superseded 2026-10-08: rule-based suggestions (accept / edit / dismiss) live in a Suggestions tile on Today, shown only when there are some. The inbox holds alerts only: no `idea` category, ideas are not copied into it, and old `idea` rows are hidden.

---

## 4. Goal Federation: Milestones, Sensors & Cadences (E-GL1)
- **E-GL1.1 Goal-Link Threading**:
  - Thread optional `goal_id: int | None` through:
    - `watch_create(name, query, ...)` and `WatchBody` schema.
    - `routine_create(text, ...)` and `RoutineText` schema.
  - When `goal_id` is supplied, register bidirectional relationship in the `goal_link` SQLite table.
- **E-GL1.2 Aggregate Goal Links Endpoint**:
  - `GET /api/goals/{gid}/links`: Returns consolidated object resolving all foreign references:
    ```json
    {
      "goal_id": 12,
      "tasks": [{"id": 1, "title": "...", "status": "done"}],
      "watches": [{"id": 3, "name": "...", "status": "active", "last_value": "..."}],
      "routines": [{"id": 5, "name": "...", "status": "active", "trigger": "..."}]
    }
    ```
- **E-GL1.3 Goal Detail UI Unification**:
  - `Goals.tsx` renders linked Milestones, linked Watches (sensors), and linked Routines (cadences) inside the expanded Goal card.
  - Top-level `/watches`, `/tasks`, and `/routines` routes remain functional for direct access but are removed from primary navigation.

---

## 5. Conversational Routines & Omnichannel Humor/Briefing (E-RT1)
- **E-RT1.1 Natural Language Routine Compilation**:
  - Conversational compiler parses user prompts like *"Every weekday at 8:00 AM, show me a funny joke on my screen and email it to me"* into structured routine steps.
  - Multi-channel step targets supported:
    - `screen.card`: Emits a high-priority morning card onto the **Today** screen.
    - `mail.send`: Dispatches drafted content via mail (waiting in Inbox for approval if untrusted).
- **E-RT1.2 Built-in Humor Tool**:
  - Add `tools.get_joke` / `tools.get_motivation` tool to `ToolRegistry` with risk tier `Risk.READ` (generates witty, clean programming/tech jokes or inspiring quotes).

---

## 6. Information Architecture & Navigation Redesign (E-NAV1)
- **E-NAV1.1 Four-Zone Navigation Layout**:
  - Sidebar collapses from 22 flat items to a streamlined, non-scrolling hierarchy:
    - **Co-Worker Hub**:
      - `Today` (`/today`): Morning greeting, weather, good news, priorities, embedded chat dock.
      - `Inbox` (`/inbox`): Unified review queue (drafts, fired watches, ideas, approvals) with badge count.
      - `Goals` (`/goals`): Objectives, linked milestones, watches, and routines.
    - **Workspace & Tools**:
      - `Apps` (`/apps`): Catalogue of connectors (Mail, Calendar, Documents, Terminal, Browser, MCPs).
      - `Activity` (`/activity`): Execution runs, receipts, and system events.
      - `Archive` (`/archive`): Historical daily logs and card archives.
    - **System**:
      - `Settings` (`/settings`): Consolidates You (profile, assistant, look, notifications), AI models, Voice, Brain & memory (memory, lessons, skills), Connections (Google, mail, MCP) and Permissions; Study, Claude Code and Backups under More. Token usage and audit live in Activity > Usage (see TASKS-settings.md).
- **E-NAV1.2 Embedded Chat Dock on Today**:
  - `Today.tsx` integrates the Chat composer and stream dock directly into the morning brief. The `/chat` route remains deep-linkable.
- **E-NAV1.3 Deprecation & Seamless Redirects**:
  - Safe redirects for legacy bookmarks:
    - `/ideas` ➔ `/today`
    - `/finance` ➔ `/apps`
    - `/skills`, `/lessons`, `/memory`, `/usage` ➔ `/settings?tab=:section`

---

## 7. Tool-Calling Default Chat (E-CHAT)
- **E-CHAT1 `web_search` Tool Registration**: `src/kai/search.py:register_search_tool` registers the
  existing `web_search()` as a `Risk.READ`, untrusted-output `ToolRegistry` tool, always available (not gated
  behind the ADK cognitive agent, unlike the conditional `dual_search` registration).
- **E-CHAT2 Tool-Calling Default Chat Loop**: free-text chat not matched by any existing slash-command/regex
  fast path (`/skills`, `/tasks`, `/browse`, `_is_routine_request`, `_is_email_query`, `/task`, `/search`,
  `/think`/`/brain`/`/react`, `/status`, task-bound sessions, attachment-grounded answers - all unchanged) is
  answered by `AgentLoop` (`src/kai/_chat_agent.py`, reusing `agent_loop.py`'s `LLMActionModel`/`AgentLoop.run`)
  restricted to `Risk.READ` tools (`mail_search`, `cal_list`, `web_search`, and any other registered READ tool),
  with the LLM deciding per-turn whether to call a tool or answer directly from `prompts/agent_chat_step.md`.
  Replaces the unconditional `self.ladder.run(...)` fallback that previously ran a full web-search tier
  regardless of classified intent - but only once real tools exist to pick from (`card_commands`/hands present);
  without hands, the ladder (or plain chat/explicit search) remains the answer engine, unchanged.

## 8. Chat Dock Removed From Today (E-NAV2)
- **E-NAV2.1 REVERTED 2026-09-28**: a persistent chat column in `Shell.tsx` (visible on every route) was tried
  and rejected by the user after seeing it live - it duplicated the dedicated `/chat` page ("small Ask Kai
  section everywhere ... we have clear chat section"). `Shell.tsx` reverted to its pre-PE-16 layout (Sidebar |
  routed content | optional companion panel). `ChatColumn.tsx` removed. Chat lives only at the `/chat` route
  (`Chat.tsx`, sidebar nav item), same as before this phase.
- **E-NAV2.2** `Today.tsx` is full-width: existing card feed unchanged, right-hand chat dock removed (not
  replaced by anything - `/chat` is the one chat surface), gains a compact `AgendaWidget` (E-CAL1). Weather
  (embedded in the existing "greeting" card) and motivation/humor cards (existing routine-generated cards in the
  same feed) are unchanged in place.

## 9. Dashboard Agenda Widget (E-CAL1)
- **E-CAL1** Compact next-3-days-of-events widget on `/today` (`ui/src/features/dashboard/AgendaWidget.tsx`),
  reusing the existing `useEvents`/`GET /api/google/calendar` hook (no new endpoint). Links out to the full
  `/calendar` route for the week view.
