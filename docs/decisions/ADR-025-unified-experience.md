# ADR-025 Unified Experience & Autonomous Co-Worker Architecture (2026-09-28)

Status: accepted.
Trigger: User feedback identifying product fragmentation (22 flat sidebar routes, cognitive overload, broken email-only idea generator suggesting drafts for newsletters and no-reply bots, disconnected watches and routines).
Specs: `docs/specs/SPEC-experience.md`.
Tasks: `docs/tasks/TASKS-experience.md` (`PE-01` through `PE-12`).

---

## 1. Context & Problem Statement
Kai was conceived as an autonomous AI co-worker that works alongside the user: motivating them, delivering curated intelligence, drafting replies to important communications for review, and executing daily routines.

Over rapid feature development across P16–P45, the application drifted into a "feature salad":
1. **Broken & Over-Indexed Email Idea Generation**:
   `Ideas._mail` flagged *every* unread thread without a user reply as "needs a reply draft", even for automated notifications, receipts, and marketing newsletters with `List-Unsubscribe` headers. Furthermore, the idea engine was hardcoded to mail/calendar/finance in `service.py`, violating the principle that email is merely an optional connector, not a hard dependency.
2. **Scattered Information Architecture**:
   The sidebar ballooned to 22 flat navigation items. Watches, Tasks, and Routines operated as disconnected top-level silos rather than supporting elements of user **Objectives (Goals)**. The standalone Ideas page duplicated the Inbox review workflow.

---

## 2. Core Decisions & Principles

### D-E1: The Co-Worker Operating Model (4 Primary Zones)
Replace the 22-item flat navigation with a structured, non-scrolling 4-zone layout:
1. **Today**: Morning executive brief (greeting, weather, curated good news, thought/joke of the day, priorities) with an embedded quick-chat dock.
2. **Activity (`/activity`)** *(updated by ADR-023)*: The single, unified actionable queue (`Needs you` / `Running` / `History` / `Alerts` tabs) backed by `/api/needs-you`. `/inbox` and `/reviews` redirect to `/activity`, and `needs_you` rows are no longer copied into the `inbox` alert table.
3. **Goals**: The organizational spine. A Goal represents a high-level outcome, holding Milestones (tasks), Sensors (watches), and Cadences (routines).
4. **Apps & Workspace**: Hub for all external connectors (Gmail, Calendar, Documents, Terminal, Browser, MCP servers). Finance is removed from top-level navigation and placed here.
*System preferences (Profile, Assistant Tone, Skills, Memory Cortex, Token Meter) are unified under Settings tabs.*

### D-E2: Three-Tier Email Actionability Triage
To eliminate false-positive reply prompts:
- **Tier 1 (Deterministic Filter)**: Immediate rejection via regex on automated local-parts (`no-reply`, `alerts`, `updates`, `billing`, etc.), automated headers (`List-Unsubscribe`, `Precedence: bulk|list`, `Auto-Submitted`), and user mute list (`ideas.mail_mute`).
- **Tier 2 (Conversational Closure Check)**: Rejection of threads ending in courtesy acknowledgments without open questions ("Thanks!", "Noted").
- **Tier 3 (Contextual Draft Review)**: Genuine inquiries generate a ready-to-review draft and surface in the **Inbox** with 1-click Approve & Send / Edit / Discard.

### D-E3: Pluggable `IdeaSource` Protocol & MCP Symmetry
- Introduce an explicit `IdeaSource` Protocol (`name`, `kind`, `enabled() -> bool`, `async fetch()`, `parse(data) -> list[dict]`).
- Individual sources (`mail`, `calendar`, `goals`, `watches`) are wrapped in `FnIdeaSource` adapters.
- Sources check connector readiness via `enabled_fn`: if Google/IMAP is not configured, the mail source is silently disabled. Kai starts and operates 100% cleanly with zero email configuration.
- Connectors in `ConnectorRegistry` can register proactive `idea_source` providers, enabling connected MCP servers to inject telemetry and ideas into Kai.

### D-E4: Goal Federation
- Thread `goal_id` through `watch_create` and `routine_create`.
- Add aggregate endpoint `GET /api/goals/{gid}/links` resolving linked tasks, watches, and routines in one call, avoiding N+1 roundtrips.
- `/watches`, `/tasks`, and `/routines` remain deep-linkable but drop off the primary sidebar.

### D-E5: Conversational Routines & Omnichannel Dispatch
- Routines can be compiled conversationally from chat ("Every weekday at 8am show me a joke on screen and email it to me").
- Support multi-channel execution: `screen.card` (Today screen morning card), `mail.send` (dispatches to inbox review or outbound mail), and desktop toasts.
- Add built-in `tools.get_joke` generator to `ToolRegistry`.

### D-E6: Tool-Calling Default Chat (no separate intent classifier)
- The router-role LLM classifier (`chat|search|task`, `prompts/route.md`) combined with an unconditional ladder
  fallback caused every non-"task" message to run a full web-search tier regardless of whether the question
  needed it (the mail/calendar-blind, always-searches-anyway bug). Rather than growing the classifier's intent
  enum (`gmail`/`calendar`/...), default chat is routed through the same `AgentLoop`/`ToolRegistry` machinery
  already used for `/think`/`/brain`/`/react` and task execution, restricted to `Risk.READ` tools.
- The model decides per turn which tool (if any) it needs; this scales to new read tools automatically
  (registry-driven) without touching the classifier or `_chat_routing.py` again.
- Write-tier tools remain out of default chat's reach for now (`max_risk=Risk.READ`) - WRITE_EXTERNAL actions
  (send mail, create events) stay behind explicit commands/review flows, a deliberate scope limit, not an
  oversight.
- Without agent hands built (`card_commands is None`), there are no tools to pick from, so the ladder (or plain
  chat/explicit search) remains the answer engine exactly as before - the new loop only replaces the ladder
  fallback once real tools exist.

---

## 3. Alternatives Considered & Rejected
- **Pure LLM Email Triage**: Running every incoming email through an LLM for classification was rejected as cost-inefficient and slow. The deterministic filter catches >90% of automated mail at 0 token cost and 0 latency.
- **Deleting Route Handlers**: Deleting `/ideas`, `/watches`, `/tasks`, `/routines`, `/finance`, and `/memory` would break user bookmarks and URL navigation. Routes are kept and redirected or deep-linked from their parent hubs.

---

## 4. Consequences
- **Positive**: Cognitive load eliminated; zero spam draft prompts; genuine co-worker experience on the Today screen; complete platform independence from email; unified review loop in Inbox.
- **Risks & Mitigations**:
  - Legacy bookmarks: Managed via TanStack Router redirects in `router.tsx`.
  - Source failures: Protected by per-source try/except error boundaries in `Ideas.candidates()`.
