# TASKS — One brain (PO-*)

Spec OB-* in `docs/specs/SPEC-onebrain.md`; ADR-015. Status: approved 2026-10-09, built 2026-10-09. TDD per CLAUDE.md protocol.
Absorbs PIX-10..PIX-14 and PIX-22 from `TASKS-ideas.md` (profile tasks PIX-01..05 are still open; the explorer reads whatever profile exists).
Code: `src/backend/kai/onebrain/` (request, catalog, selector, brain, context, journey, explorer, api, routing_eval). Tests: `tests/test_onebrain.py`,
`tests/test_explorer.py`, `tests/test_one_door.py`, `tests/test_routing_golden.py`, golden sets in `tests/golden/`.

| ID | Status | Task | Spec | Deps |
|---|---|---|---|---|
| **O0 Baseline** | | | | |
| PO-00 | [x] | Entry-point inventory: `tests/test_one_door.py` AST-scans every model/tool call outside `onebrain/`; each module classified infra/brain/node/routed/bypass. Started with 17 bypasses; **0 bypasses left** | OB-1 | - |
| PO-01 | [x] | Golden routing set (64 rows, 11 bn, 10 slash + plain twins) + scorer; baseline = old routing: plain 0.0, slash 1.0, overall 0.156 | OB-3 | - |
| **O1 Front door** | | | | |
| PO-02 | [x] | `onebrain/`: `Request` (origins, actors, slash -> hints), `Brain.decide` (Decision: shape, capabilities, tools, plan tree, playbook), `Brain.handle` (runs the host's executors, records the journey), `Brain.think` + `BrainLLM` (background door) | OB-1 | PO-00 |
| PO-03 | [x] | Perceive resolvers stay first in `_dispatch` (pending answer, card ordinal follow-up) and the chat-only context (task-bound chat, attachments, open page, task/run questions, unsure site) became `_chat_shape` decisions | OB-2 | PO-02 |
| PO-04 | [x] | `_dispatch` = resolvers -> `Request` -> `Brain.handle(decision)` -> `_execute(decision)`; `_route` moved into the brain; every slash word is a hint in `request.SLASH` (one table) | OB-1, OB-10 | PO-03, PO-21 |
| **O2 Capability catalog** | | | | |
| PO-10 | [x] | `Capability` + `Catalog.build(registry, skills_dir, agents)`: curated cards (when to use, en+bn examples, weighted triggers), every other registry/MCP tool from its description, unhealthy = shown with the reason, never offered | OB-3 | PO-02 |
| PO-11 | [x] | Skills as capabilities: 9 SKILL.md files got `when_to_use/examples/tools`; a picked skill pins its tools and its playbook goes into the loop history / plan brief (`Decision.playbook`) | OB-3 | PO-10 |
| PO-12 | [x] | Agents as capabilities: `stock_analysis` (rule plan, starts the review), `browser_run` (plain words start a browse run), `desktop_run` (offers the desktop_* hands), `delegate`/`code_task` (proposal or tool), `explore_ideas` | OB-3, OB-4 | PO-10 |
| PO-13 | [x] | Selector: hints + weighted triggers + IDF words + optional embeddings + learned priors + health; the model's `use` pick in `understand` (L call it already makes). Golden 0.984/1.0; holdout-1 1.0 (one tuning round); holdout-2 rules-only 0.714/0.821 measured untouched. Live with the real 4B model: 49/54 and 24/28 before the live fixes (see PO-70) | OB-3 | PO-11, PO-12, PO-01 |
| **O3 Always plan** | | | | |
| PO-20 | [x] | Rule plans (no model call): greeting/chitchat, hinted capability, task status, strong stock-review match; every Decision carries a plan tree | OB-4 | PO-13 |
| PO-21 | [x] | Plan shapes `reply`, `ladder`, `loop`, `decompose`, `agent`, `card`, `task_status`, `proposal`, `search`, `think`, `admin`, `compose`, `ask_user` (site check / clarification). Planner's tool catalog = baseline `THINK_TOOLS` + the brain's READ picks. Not built: `skill`/`agent` as nodes *inside* model trees (agents run as 1-node plans or as loop tools) | OB-4, OB-5 | PO-13 |
| PO-22 | [x] | `decide`: choice questions ("should I", "which is better", "X vs Y", bn) end in a Decision section (options, criteria, recommendation, confidence, what would change it), findings only. Rendered by the existing answer view (no new block type) | OB-5, OB-6 | PO-21 |
| PO-23 | [x] | Card commands are the brain's `card` rule plan; `chat_cards` is now only its executor (node). Bespoke card rendering kept: the UI cards are already structured blocks | OB-6 | PO-20 |
| PO-24 | [x] | Guards: rule plans make no model call (`_nollm` tests), selection < 150 ms on a 140-tool catalog | OB-11 | PO-20 |
| **O4 Context** | | | | |
| PO-30 | [x] | `ContextBuilder`/`ContextPack` (date, profile, memory, goals, outcomes, journeys, origin, thread; budgeted render; `only=` builds just what a job needs); Cognition adds journeys | OB-2 | PO-02 |
| PO-31 | [x] | The existing rolling chat summary now survives the 6-turn cut (`thread_lines` keeps the summary line + last turns) | OB-2 | PO-30 |
| PO-32 | [x] | Origin history: background `think` calls see this job's own earlier runs (`JourneyStore.origin_history`) | OB-2 | PO-30 |
| **O5 Learn** | | | | |
| PO-40 | [x] | `journey` table (`outcome`, not `status`: a record, not a job); written for every chat turn, background compose call, routine run and finished task | OB-7 | PO-04 |
| PO-41 | [x] | Reflection after failed/fallback runs (L, cap 10/day, `src/ai/prompts/reflect_journey.md`) -> lessons on capability cards | OB-7 | PO-40 |
| PO-42 | [x] | Priors per capability (Beta prior, 60-day half-life, feedback counted) -> selector score; refreshed when a journey ends | OB-7 | PO-41, PO-13 |
| PO-43 | [x] | Similar past requests + their outcome + the user's correction in Cognition context and the ContextPack | OB-2, OB-7 | PO-40, PO-30 |
| PO-44 | [x] | Same plan shape done well 3+ times -> draft SKILL.md + pending approval (daily job `skill_proposals`, existing approval gate) | OB-7 | PO-41, PO-11 |
| PO-45 | [x] | `brain_feedback` joined to journeys at read time (message id / run id); the memory learner already runs after every chat turn (`_after_turn`) | OB-7 | PO-40 |
| **O6 Background via brain** | | | | |
| PO-50 | [x] | Brief, AI news, idle, style, dream (local + H1 lessons), routine parsing, jokes/motivation, goal plans, delegate router get `BrainLLM` (each call a brain compose step + journey + optional context); routine runs record journeys. Deviation: no `src/ai/prompts/goals/*.md`; each job keeps its own prompt as the compose node | OB-8 | PO-21, PO-30 |
| PO-51 | [x] | Task path thinks through the brain: orchestrator plan/review/summary/reflect via `BrainLLM` with profile/memory/goals/journeys, soft steps on the local tier (now ledgered), skill picked by the brain's selector, one journey per task; PlanFlow likewise. Deviation: the orchestrator keeps its checkpointed task table (not an `agent_run kind=task` tree) | OB-8 | PO-21, PO-12 |
| PO-52 | [x] | Retired `manager.py` (+ spike test) and the legacy ADK chat path `_stream_cognitive`; one-door allow-list has no bypass left | OB-1 | PO-50, PO-51 |
| **O7 Explorer (ideas from the world)** | | | | |
| PO-60 | [x] | Signal sources in `feeds.DEFAULT_FEEDS["explore"]`: GitHub trending (new parser), HF trending models/spaces (new parser), HF papers, arXiv, Show HN, Product Hunt, Reddit SomebodyMakeThis/AppIdeas, tech/business/world news; every item dated and tagged with a kind | OB-9 | PIX-01, PIX-02 (open: explorer uses the profile as it is) |
| PO-61 | [x] | `onebrain/explorer.py` + `src/ai/prompts/explore.md`: gather -> filter (age, seen 30 d, avoid) -> rank per lens (novelty vs the user's past, momentum, fit) -> one brain `think` (H1, local fallback); daily job `idea_explorer`; tool `explore_ideas`; `POST /api/brain/explore` | OB-9 | PO-60, PO-50 |
| PO-62 | [x] | Guards: cited fresh signal of the same lens, numbers must be in the cited text, at most one idea extending past work, 30-day repeat check, avoided topics | OB-9 | PO-61 |
| PO-63 | [x] | Idea card: What's new [n] / Why you / Learn-build + tool / First step (30 min) / Effort, cited source links; actions More like this, Not for me (+why), Save as goal; Discuss (existing) opens it in chat where the brain plans it | OB-9 | PO-61 |
| PO-64 | [x] | Card feedback -> lens weights (+0.1 / -0.15) and 30-day topic cooldowns (title words + the user's reason) | OB-9 | PO-63, PO-45 |
| PO-65 | [x] | Idle-brain ideas off by default (`idle.enabled` false), dream "what if" ideas opt-in (`ideas.dream`); dream keeps consolidating memory | OB-9 | PO-63 |
| **O8 Acceptance** | | | | |
| PO-70 | [~] | Done live without paid calls: decide runs on the real local model (golden 50/54, holdout-2 26/28), turns in the running scratch app (greeting, unavailable image, /tasks; journeys recorded), Today ideas deck + feedback. Left for the user: a live `stock analysis of Reliance` turn (the review calls Claude first) | all | PO-52 |
| PO-71 | [!] | Needs the user: one explorer run with H1 + rate 5 ideas (>= 3 useful and >= 4 not about past work). A local-tier run was done to check the pipeline (PROGRESS) | OB-9 | PO-65 |
| PO-72 | [x] | Full Python suite 3077 passed / 0 failed; UI vitest 188 passed, tsc + eslint clean; docs (CLAUDE.md, HLD.md section 4, SPEC OB-12, PROGRESS) | - | PO-70 |
