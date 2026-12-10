# SPEC — One brain (OB-*)

Status: approved 2026-10-09. ADR-015. Tasks `docs/tasks/TASKS-onebrain.md`.

## OB-0 Shape

```mermaid
flowchart LR
  subgraph IN["Every origin"]
    C[chat] --- S["slash = hint"] --- B[UI button] --- CH[channel] --- M[MCP client] --- R[routine / schedule / watch / proactive]
  end
  IN --> REQ["Request"]
  REQ --> P1["1 Perceive<br/>understand + ContextPack"]
  P1 --> P2["2 Select<br/>CapabilityCatalog top-k"]
  P2 --> P3["3 Plan<br/>task tree (rule 1-node or model)"]
  P3 --> P4["4 Execute<br/>TreeRunner via Executor"]
  P4 --> P5["5 Collate & decide<br/>synthesize, freshness, completeness, critic"]
  P5 --> P6["6 Act<br/>Tree.action → review"]
  P6 --> P7["7 Present<br/>answer cards"]
  P7 --> P8["8 Learn<br/>journey, reflection, priors, skill proposals"]
  P8 -. priors + lessons .-> P2
  P8 -. journeys .-> P1
  subgraph CAT["Capability catalog"]
    T[tools] --- SK[skills] --- MC[MCP tools] --- IG[integrations] --- AG["agents: browser, desktop, delegate, stock review, roles"]
  end
  CAT --> P2
```

## OB-1 Request (front door)

`Request{origin: chat|slash|button|channel|mcp|routine|schedule|watch|proactive, actor: user|routine|scheduler|system, text, session, hints: [capability names], attachments, parent_run, interactive}`.

- `Brain.handle(req) -> AsyncIterator[event]` with the existing stream vocabulary (`status|plan|node|thought|tool_call|tool_result|review|delta|final|error|escalated`).
- `actor`/`interactive` feed `policy.Ctx` exactly as today (routines stay stricter).
- Guard test `test_one_door.py`: AST scan; outside `onebrain/`, no module may call `GatewayLLM.ask/stream`, `Executor.execute` or `ToolRegistry.call` except allow-listed infrastructure (presenter layout, embeddings, the brain itself, tool handlers calling sub-tools). New entry points fail the test until routed.

## OB-2 Perceive

1. **Resolvers first** (no model): pending question answer (`_resolve_pending`), ordinal follow-up on last cards (`_card_followup`), task id references (`parse_task_query`). They do not answer; they **rewrite the request** (resolved entity, task id) and attach context.
2. `understand` (existing, L) → standalone query, intent, live, size. Slash hints skip intent guessing for the hinted capability.
3. **ContextPack** (one object, one builder, used by planner, nodes and synthesis):
   - conversation: rolling thread summary (L, refreshed every 6 turns, stored on `chat_session`) + last 6 turns verbatim;
   - working memory (`workmem`), attachments / live page excerpt;
   - recall (`brain.recall`), profile, active goals, style;
   - **journeys**: top 3 similar past journeys (what was asked, which capabilities/plan, outcome, user feedback);
   - origin history for non-chat (routine's last runs, watch's last observations);
   - date anchor (freshness).
   Budget-trimmed per tier (`LOCAL_PROMPT_CHARS` for L).

## OB-3 Capability catalog and selection

- `Capability{name, kind: tool|skill|mcp|integration|agent, description, when_to_use, examples: [phrases en+bn], risk, cost, latency, health (probe), entry (tool name or agent runner), prior (learned)}`.
- Sources: `ToolRegistry` (incl. MCP-registered tools), `skills/*/SKILL.md` (new frontmatter: `when_to_use`, `examples`, `tools`), agent adapters (browser_run, desktop_run, delegate job, stock review, role runs), connector status.
- Skills are **playbooks**: selecting a skill injects its steps/pitfalls into the plan prompt and node prompts and pins its listed tools.
- **Selection**: hints pinned → embedding similarity (query vs description + examples) + keyword → reweighted by learned prior and health → top-k (k=12, plus pinned, plus always-on `web_search`, `read_page`, `recall_memory`). Unhealthy capabilities are shown as unavailable with the reason, never offered.
- Golden routing set `tests/golden/routing.jsonl` (≥ 60 lines, en + bn): e.g. "stock analysis for Reliance" → `stock_analysis`; "Reliance share price now" → `market_quote`; "any mail from Rahul?" → `mail_search`; "book a slot tomorrow" → `cal_find_free`; "open messo and find shoes" → `browser_run`; "fix the failing test in repo X" → `delegate`. Pass bar: top-k recall ≥ 95 %, top-1 ≥ 85 %.

## OB-4 Plan (always)

- Every request yields a `Tree` (existing `planner.Tree`, persisted on the run row).
- **Rule plans** (no model call): greeting/thanks → 1 `reply` node; hinted single capability with clear args → 1 capability node (`/mail from:boss`, "show my agenda"); task-status question → 1 `tasks` node.
- **Model plans**: everything else, L first, H1 on evidence (unchanged ADR-008/014 rules). The plan prompt sees the selected capabilities + ContextPack, not the full tool list.
- New node kinds: `skill` (run a playbook-guided bounded loop), `agent` (start a durable sub-run: browser / desktop / delegate / stock review / role; await it or detach to the work board with a link), `ask_user` (one clarifying question, run pauses `needs_user`), `decide` (options + criteria + recommendation over findings).
- Kinds kept: `resolve`, `lookup`, `tool`, `compare`, `compute`; writes stay `Tree.action` → review.
- The planner may use any capability with `risk <= READ` in nodes, and any capability as `Tree.action` or `agent` (agents carry their own policy/review). This removes the fixed `THINK_TOOLS` set.

## OB-5 Execute, collate, decide, act

- `TreeRunner` unchanged in spirit (rolling pool, caps, honest empty/skipped). Node executors: `lookup` (web pipeline), `tool` (Executor), `skill`, `agent`, `compare/compute/decide` (tool-less model call), `reply` (plain model reply — this is where the old chitchat path lives), `ladder` (the answer ladder becomes a node executor for stable knowledge).
- Collate = existing synthesize + completeness gate + freshness gate + critic (critic never authors).
- `decide` output shape: options, criteria, evidence per option, recommendation, confidence, what would change the decision.
- Act = existing `_run_plan_action` path (pre-tainted, review).

## OB-6 Present

Unchanged (ADR-013). Rule-plan capability results (mail list, agenda, finance) map to card blocks (`list`, `table`, `stats`) instead of the bespoke `chat_cards` renderer.

## OB-7 Learn

- **Journey** row per run: `journey(id, run_id, origin, query, intent, capabilities json, plan json, node_outcomes json, tiers, tokens, cost, ms, status, feedback, lesson)`.
- **Reflection** after `final`, off the critical path, L tier (H1 only for failed or user-corrected runs): writes 0–2 lessons `{capability, condition, advice}` (e.g. "for 'stock analysis' requests use stock_analysis, web search alone gave no fundamentals"). Lessons join the capability card (shown to selector and planner).
- **Priors**: per (capability, intent cluster) success rate from journeys + feedback; feeds selection weights. Decays (half-life 60 days).
- **Corrections**: user says "wrong"/edits/thumbs-down → attached to the journey; next similar request sees "last time this went wrong because …" in ContextPack.
- **Skill proposals**: same plan shape succeeded ≥ 3 times with positive or no feedback → draft SKILL.md (when_to_use, examples, steps, tools) → existing approval gate (`approvals.py`).
- **User facts**: existing `Learner`/`Memorizer` runs on every chat journey (not only some paths).

## OB-8 Background through the brain

- Scheduler jobs (brief, AI news, idea explorer, dream, backups excluded — no model), routines, watches, proactive triggers and channel messages build a `Request` (`origin=schedule|routine|watch|proactive|channel`, `actor` set, `interactive=False` unless the user is present) and call `Brain.handle`. Each has a **goal template** in `prompts/goals/*.md`.
- Task path: a confirmed task proposal is a durable brain run (`agent_run kind=task`), plan = tree, coding nodes = `agent:delegate` / `agent:coder`. `orchestrator.py` review/fix loop becomes the `critic` + a bounded `fix` node; `manager.py` retired.

## OB-9 Explorer — ideas from the world, not from the past

Goal template `explore`, scheduled daily after the morning brief, also on demand ("give me new ideas"):

1. **Gather fresh signals** (one node per source, parallel): arXiv + HF papers, HF trending models/spaces, GitHub trending, Show HN / HN top, Product Hunt, Reddit "is there an app", AI lab blogs, world + India news (existing `feeds`, `ai_news`, PIX-10 sources). Each item: title, url, date, summary.
2. **Filter**: age ≤ 7 days (papers ≤ 14); drop seen urls (30-day dedupe); drop `avoid` topics.
3. **Cluster + rank**: novelty (distance from the user's own past topics/journeys), momentum (stars, upvotes, mentions across sources), fit (profile role, goals, lenses).
4. **Draft per lens** (app gap, solo venture, learn now, open source, act on events — SPEC-ideas IX lenses): one idea each, shape:
   *What's new* (signal, cited, dated) → *Why it matters to you* → *Learn / build*: concrete tool, repo or model to use → *First step* (≤ 30 min) → *Effort*.
5. **Guards**: ≥ 1 fresh outside citation per idea; numbers must appear in cited text; at most 1 idea per batch with cosine ≥ 0.6 to the user's own past work ("extend" slot); no live facts from memory.
6. **Present** as the Today ideas deck; actions: more like this / not for me (+reason) / save to goals / discuss (opens chat with the idea as context) / start (creates a plan: "learn X with Y").
7. **Learn**: feedback → lens weights, topic cooldowns, source weights.

Replaces idle-brain idea cards and dream "what if" cards on Today (both off by default; dream keeps consolidating memory).

## OB-10 Slash commands after this track

Kept as **hints** (palette generated from the catalog): `/stock` → `stock_analysis`, `/browse` → `browser_run`, `/mail` → `mail_search`, `/agenda` → `cal_list`, `/finance`, `/docs`, `/goals`, `/routine` → `routine_create`, `/search` → force fresh web, `/think` → force model plan with H1 allowed, `/task` → durable task run.
Removed as separate routes: `/skills`, `/tasks`, `/status`, `/reviews`, `/routines`, `/brain`, `/react` (questions in plain words, or UI pages).
Rule: a slash hint and the same request in plain words must give the same capability and plan (golden set covers both forms).

## OB-11 Non-functional

- Latency: rule plan answer first token ≤ 1.5 s over plain reply baseline; selection ≤ 150 ms; reflection never on the critical path.
- Cost: no new H1 calls on the critical path; reflection L only (H1 for failures, capped 10/day).
- Every stage degrades, never blocks: selector down → pinned + always-on + full list (names only); planner down → 1-node loop plan; ContextPack part down → skipped with a log line; learning down → skipped.
- Every model call ledgered (A-U); every side effect via Executor (ADR-006).

## OB-12 As built (2026-10-09) - differences from the text above

- **OB-1** Package is `kai/onebrain/` (`kai/brain.py` is the recall store). `Brain.handle(req, run, decision=)` runs the host's executors: chat passes `_execute` (saves messages, streams), background passes nothing and uses `Brain.think` / `BrainLLM` (a 1-node compose plan per call). The one-door test classifies every model/tool caller; "routed" = the module calls an injected handle that services sets to `BrainLLM` (proven by a wiring test).
- **OB-3** Embeddings are supported by the selector but not switched on in production: on the event loop the embedder falls back to hash vectors, which add noise. Meaning comes from the `use` field the understanding call (already made for every plain message) now returns, picked from the selector's shortlist; a strong trigger still outranks it (ADR-014: rules may force, never reverse).
- **OB-4** Node kinds `skill`/`agent`/`decide` inside model-made trees are not built. Skills steer through their playbook (`Decision.playbook`) and pinned tools; agents run as 1-node plans (stock review, browser run) or as loop tools (delegate, desktop hands); `decide` is a synthesis mode.
- **OB-6** Card commands keep their own card rendering; the decision to show them is the brain's.
- **OB-8** No `prompts/goals/*.md`: each background job's existing prompt is the compose node. The task path keeps the orchestrator's checkpointed task table; its thinking goes through the brain.
- **OB-9** Profile fields from PIX-01/02 (role, lenses, avoid) are not built yet; lens on/off and avoid live in settings `explore.lenses` / `explore.avoid`, and fit uses whatever the profile has.
- **OB-10** All slash words stay as hints (one table, `request.SLASH`); `/skills`, `/tasks`, `/status`, `/reviews`, `/routines`, `/brain`, `/react` are aliases, not separate code paths.
