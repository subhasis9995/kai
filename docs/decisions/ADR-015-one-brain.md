# ADR-015 — One brain: every request goes through one think → act → learn pipeline

Status: accepted 2026-10-09 (user approved; extra slash commands removed as routes per OB-10). Spec: `docs/specs/SPEC-onebrain.md` (OB-*). Tasks: `docs/tasks/TASKS-onebrain.md` (PO-*).
Builds on ADR-008 (one cognition), ADR-011 (digital brain), ADR-014 (core thinking model). Absorbs the idea generation part of `SPEC-ideas.md`.

## Context — what the code does today (review 2026-10-09)

The brain exists (`cognition.Cognition`, `decompose.Decomposer`, `planner`, `tree_exec`, `understand`) but it is **one route among many**, not the front door.

| # | Gap | Where |
|---|---|---|
| 1 | Fast paths skip the brain: pending answers, card follow-ups, `/skills`, `/tasks`, `/mail /agenda /finance /docs /reviews /goals /routines /routine`, `/stock`, `/browse`, `/search`, `/status`, attachment Q&A, live-page Q&A, task Q&A, `parse_task_query` regexes, free-text site check | `_chat_routing._dispatch` (lines 22-127) |
| 2 | After `understand`, three of five outcomes skip the brain: chitchat → plain reply, stable fact → answer ladder, task → proposal card → separate orchestrator | `_dispatch` tail |
| 3 | Skills (`skills/*/SKILL.md`) are invisible to the brain. Only the task orchestrator calls `list_skills/load_skill` | `orchestrator.py:121`, nothing in `cognition.py` |
| 4 | Free text "stock analysis for Reliance" is unreliable: a multi-step plan may only use `THINK_TOOLS` (no `stock_analysis`), so it web-searches instead; a direct run shows the local model ~101 flat tool lines and hopes it picks the right one. No capability hint, no routing test | `decompose.py:30`, `agent_loop.render_tools` |
| 5 | Background work has its own pipelines, not the brain: morning brief, AI news, idle ideas, rule ideas, dream, routines, watches, proactive, task orchestrator (`manager.py` + `orchestrator.py` with its own plan/review/reflect) | `brief.py`, `idle.py`, `automation/*`, `orchestrator.py` |
| 6 | Context is thin: last 6 history lines (`Cognition.max_turns=6`); background runs get no conversation or journey context | `cognition._build_history` |
| 7 | Learning is narrow: `outcomes` records tool success/failure per goal; nothing learns *which capability and plan worked for which kind of request*, nothing turns repeated successful plans into skills, chat corrections are not tied back to the plan that failed | `outcomes.py`, `feedback.py` |
| 8 | Ideas come from the past, not the world: idle brain uses interests + last chat topics; rule ideas use mail/goals; dream turns old tasks (snake game) into "what if" cards. Nothing reads fresh papers, repos, launches or news and says "learn this, build that with this tool" | `idle.py`, `automation/ideas.py`, `dream.py` |

## Decision

1. **One front door.** `Brain.handle(Request)` is the only way any work starts: chat, slash command, UI button, channel message, MCP client, routine, schedule, watch, proactive trigger. A guard test fails if a new entry point calls a model or a tool any other way.
2. **One pipeline**, every time: **Perceive → Select → Plan → Execute → Collate & decide → Act → Present → Learn.**
3. **Everything the brain can use is a capability** in one catalog: tools (registry), skills (SKILL.md playbooks), MCP tools, integrations (Google, finance, documents), agents (browser, desktop, Claude Code delegate, stock review, role sub-agents). The brain picks capabilities by understanding, never by slash command.
4. **Slash commands become hints**, not routes. `/stock Reliance` = "pin capability `stock_review`"; typing "can you do a stock analysis of Reliance" must reach the same capability. A golden routing set (English + Bengali) enforces it.
5. **Always a plan.** Every request produces a task tree. Size scales with the job: a greeting is a 1-node plan made by rules (no extra model call, no extra latency); a stock or travel question is a multi-node tree with fresh fetches, collation and a decision. The structure is always the same, so trace, work board, learning and cards work the same everywhere.
6. **Always context.** Chat: the whole thread (rolling summary + recent turns), not 6 lines. Non-chat: the request's own history (routine's past runs, watch's past observations) plus profile, goals, memory and similar past journeys.
7. **Always learning.** Every run leaves a *journey* (request, understanding, capabilities, plan, node outcomes, cost, answer, user feedback). Reflection turns journeys into capability priors and lessons; repeated successful plans become skill proposals (approval gate kept).
8. **Ideas are exploration, not recall.** The idea generator is a scheduled brain goal that must start from fresh outside signals (papers, repos, launches, news, events) and connect them to the user. An idea that cannot cite a fresh outside source is dropped. At most one idea per batch may extend the user's own past work.

Unchanged: tier doctrine (L → H1 → H2), Executor + policy for every side effect, taint, freshness, honest capabilities, durable runs, work board.

## Consequences

- `_dispatch` shrinks to: build `Request` → `Brain.handle`. Fast paths survive only as *resolvers inside Perceive* (pending answer, ordinal follow-up "the second one") and as *rule plans* (card commands become 1-node plans whose result the presenter draws as cards).
- `ladder`, plain chat reply and `orchestrator` stop being routes; they become plan shapes / node executors inside the brain. `manager.py` (old ADK manager) and the legacy `_stream_cognitive` path are retired.
- Cost: a 1-node rule plan adds no model call. Capability selection adds one embedding lookup. Reflection runs after the reply, on L, off the critical path.
- Risk: one pipeline is a single point of failure → every stage degrades (selector fails → full catalog; planner fails → 1-node loop plan; learning fails → silently skipped), same rule as today's `_assemble_context`.

## Alternatives rejected

- *Keep fast paths, add more intents to `understand`.* Grows the regex/route forest the user complained about; skills stay invisible.
- *Give the loop all ~101 tools and a bigger model.* Local window is 8k tokens; selection quality drops with list length; H1 for every turn breaks the cost doctrine.
- *Separate idea pipeline (SPEC-ideas as written).* Works, but a second brain. The signal sources and guards from SPEC-ideas are kept; they run as a brain goal.
