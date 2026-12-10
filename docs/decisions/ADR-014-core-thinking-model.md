# ADR-014 - One core thinking model for chat (understand -> plan -> do -> answer)

Status: accepted 2026-10-08 (user: "integrate this as core thinking model - multiturn and smallest task breakdown in all possible ways along with live data search").
Context: `docs/analysis/ANALYSIS-chat-brain-architecture-2026-10-08.md`. Spec: `docs/specs/SPEC-thinker.md`. Tasks: `docs/tasks/TASKS-thinker.md`.

## Decision
1. Every plain chat message (after the explicit-command doors) is first **understood** by one L-model call that sees the chat and returns the standalone question, intent, whether live data is needed, and whether the job is one step or several. It replaces the separate `route` call, the optional follow-up rewrite and the keyword gate (the gate stays as a safety net that can force a plan).
2. A multi-step job becomes a **typed task tree** whose steps are web look-ups, READ-only tool steps (mail, calendar, documents, memory, markets), resolve steps and merge steps. The tree runner (PI-62..64) executes it as a rolling pool.
3. **Writes never run inside a plan.** Plans are READ-only; anything that changes the world still goes through the existing loop/executor and its approvals (ADR-006).
4. **L first, escalate on evidence** (ADR-008 D1). Trivial messages (commands, greetings, pending-question answers) skip the model.
5. Every decision is **visible**: the first "Reasoning steps" line states the understanding; the live card shows the plan.
6. Any stage that fails falls back to the previous behaviour; the thinker never turns a model outage into an error.

## Consequences
- Cost: no extra L call for ordinary messages (it replaces `route`); multi-step jobs cost more calls, bounded by the tree caps.
- A wrong "direct" verdict is possible; the rule net and the logged decisions make it visible and fixable.
- Explicit slash commands keep their exact behaviour.
