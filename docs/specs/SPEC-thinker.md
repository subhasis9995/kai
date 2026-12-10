# SPEC - core thinking model (TH-*)

ADR: `docs/decisions/ADR-014-core-thinking-model.md`. Builds on SPEC-decompose (DP-*).

## TH-1 Understanding
`understand.think_about(ask, text, history, *, rules) -> Understanding` with
`Understanding{text, query, intent, size, live, reason, source}`.
- `intent`: `chitchat | answer | lookup | personal | action | task | browse` (what kind of request).
- `size`: `direct` (one step) or `multi` (several sub-questions or tools).
- `live`: the answer depends on current data (prices, schedules, news, availability).
- One L call (kind `understand`), JSON only. Input: last 6 turns (assistant replies cut to 300 characters, fenced as context) + the new message. The prompt says: resolve pronouns and omitted places/names from the chat, keep the user's new subject, never answer, never copy an earlier reply.
- Rule skip (no model): slash commands, 1-2 word greetings/acks, empty history with <=2 words -> `chitchat/direct/source=rule`.
- Safety nets (code, after the model): `size=direct` but `planner.should_plan(query)` -> `multi` (`reason` says "rules"); `live=False` but `freshness.classify(query)` is live/recent -> `live=True`; query empty/over 300 characters/equal to an earlier assistant reply -> fall back to `turn_intent` + rules.
- Model failure or invalid JSON twice -> rule understanding (`source=rules`), never an error.

## TH-2 Routing in chat
In `_dispatch` free-text branch (after pending, card follow-up, attachments, live page, task-status, site check):
`intent=task` -> existing clarification/proposal. `size=multi` -> `_stream_decomposed`. Everything else -> `_agent_chat` with the standalone query and the live hint. `/think /brain /react <q>` run the thinker with `size=multi` forced when the planner can make a plan, else Cognition as today.

## TH-3 Live data
`Understanding.live` is passed to `Cognition.stream(live=True)`: a STABLE goal is treated as RECENT, so the existing fetch-first guard applies. In a plan, every `lookup` node is fetched live by construction; the answer says when it was fetched.

## TH-4 Typed, tool-scoped plan
Node kinds: `resolve | lookup | tool | compare | compute`. A `tool` node has `tools: [names]` chosen from the catalog the planner is given (READ tools only, allowlist `THINK_TOOLS`): mail/calendar/document/memory/market. `parse_tree` drops unknown or non-READ tools (the node becomes a web `lookup`). The plan prompt receives the catalog (name + short description) and a short brief about the user (profile/memory, bounded).

## TH-5 Tool leaves
A `tool` node runs a bounded READ-only `AgentLoop` (4 steps) restricted to its tools. If the loop does not finish but tool results exist, one L `tree_extract` call over the results answers; no results -> NOT FOUND. Findings from tool nodes cite the tool (no URL).

## TH-6 Traceability
`meta.understood = {query, intent, size, live, reason, source}`; first "Reasoning steps" line: `Understood: <query> (<intent>, <size>, live data|stable)`; status line "Understood as: ..." when the text changed or the job is multi-step. Decomposed turns keep their per-node lines. No new UI component.

## TH-7 Limits
Plans stay READ-only (ADR-014 #3). Tree caps unchanged (8 nodes, depth 2, 150 s). Understanding adds no extra model call versus today's `route` call.
