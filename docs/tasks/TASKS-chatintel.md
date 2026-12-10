# TASKS - Chat intelligence (PI-series)

Same protocol as `TASKS.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; failing test first; log to `PROGRESS.md`; update `NEXT`).
Analysis and finding ids (C-*, M-*, I-*, B-*): `docs/analysis/ANALYSIS-chat-intelligence-2026-10-06.md`. Trigger: chat `30d0eb045af0`.
Every external LLM call goes through the usage ledger; every side effect through ToolRegistry + policy.

## Done (2026-10-06, for the record)
- [x] PI-00 · Detached turns (`turn_runner.py`), `/stream` re-attach, `/stop` cancels, unread flag, `running` in sessions list, UI re-attach + dots (B-1..B-5)
- [x] PI-01 · `resolver.py` search-grounded typo check for `/browse`, pending question in `chat_session.state`, `classify_reply` (I-1, I-2, I-3b)
- [x] PI-02 · Confirmed aliases in cortex (`alias_of`), `_after_turn` learner + episode hook, `Memorizer.learn` reads command arguments (M-1..M-3, M-6)
- [x] PI-03 · `/browse` gets conversation recap + cortex recall; `/search` gets history; card follow-up refinement; fenced+bounded run text; rolling summary (C-1, C-3 partly, C-4..C-6, M-4 partly)
- [x] PI-04 · Scripted replay of the reported chat with a fake model (`test_replay_of_reported_chat`)

## Phase I1 - Close the context gaps
- [x] PI-10 · `/task` planner receives a bounded, fenced conversation brief without changing the task text (store it in `meta.context`, planner reads it) · finding C-3 · test: `/task` after a discussion plans with the earlier constraint
- [x] PI-11 · Cards get a `TurnContext` (history brief, profile, recalled facts) not just `(cmd, arg)`; `/mail` etc. can use "the second one" via `last_card` results · finding C-2 · test: `CardCommands.run(cmd, arg, ctx)` asserted with a fake registry
- [x] PI-12 · Replace regex-first routing: plain text goes to the brain; `_STATUS`/`parse_task_query` become fast paths only; follow-ups resolved from working memory (`last_run_ref`, `last_entities`) · finding C-4, I-4 · test: three phrasings of "are you done" all report the latest run
- [x] PI-13 · Pending-question support beyond browse: `/task` proposal ("here is what I will do, ok?"), ambiguous plans, with `classify_reply` · finding I-5 · test: ambiguous request asks once, resumes on any-phrasing yes

## Phase I2 - Resolver and honesty
- [x] PI-20 · Resolver for free-text browse/search intents (cognition path), not only `/browse` · finding I-1 · test: "open messo" in plain text asks the Meesho question
- [x] PI-21 · Resolver for other entities: mail sender, person, file name (profile + memory aliases first, then search) · finding I-1 · test: stubbed contacts
- [x] PI-22 · Offline degrade: when the model or search is down, ask the user instead of acting on the raw name; say why · finding I-2 · test: llm raises -> asks, no run started
- [x] PI-23 · Task-agent hint: browser agent prompt may call a resolver tool instead of guessing domains (ADR-008 D5: register only with a probe) · finding I-6

## Phase I3 - Lifecycle and memory
- [x] PI-30 · Browser/agent run completion sets unread, notifies, writes an episode and updates working memory; "done/needs_user" posts a chat message · finding B-5, M-1 · test: run finishes while chat closed -> unread + one notification
- [x] PI-31 · Restart safety: detached turn rows persisted; on boot mark `interrupted` and offer resume; `running` also derived from run rows after restart · finding B-4 · test: simulate restart
- [x] PI-32 · Stop during a detached turn saves the partial reply "(stopped)"; no ready-notification on cancel or error · finding B-3 · test: stop mid-stream, one saved partial, zero notifications
- [x] PI-33 · Decisions D1-D4 from the analysis signed off by the user (typo policy, resolver web source, learning scope, restart behaviour) and recorded in an ADR note · test: none

## Phase I4 - Verification
- [x] PI-40 · UI tests: re-attach shows live partial, running dot, unread dot clears on open, Stop calls `/stop` (vitest, fix the node worker OOM first or run per-file) · finding B-2
- [x] PI-41 · Fix or isolate the vitest worker OOM crashes (exit 134) seen on baseline
- [x] PI-42 · Full Python suite run, zero new failures vs baseline; ruff clean on touched files
- [ ] PI-43 · Live acceptance with a person: real model + real browser replay of chat `30d0eb045af0` (typo -> confirm -> browse -> "are you done?" -> new chat remembers), plus leave-and-return during a run · needs user
- [ ] PI-44 · Commit the work in reviewable pieces (turn runner, resolver+state, memory hooks, UI) · needs user go-ahead

## Phase I5 - Turn understanding (chat e8aecb8f522a, 2026-10-08)
- [x] PI-50 · Every free-text message is read against the conversation first: `turn_intent.understand` (rules first, L-tier `contextualize` only for follow-ups) rewrites "ok, then train service?" into a standalone request used by router, freshness, brain goal, task proposal and presenter; the raw text is still what the chat stores. Brain gets the earlier conversation as one labelled context block (a small model copied the previous reply from loose `assistant:` lines). Bus/train/flight route questions count as fresh data (`freshness.is_travel`, ladder `time_sensitive`) · test: tests/test_turn_intent.py (9, incl. replay of the reported chat)
- [ ] PI-51 · Brain answers to listy questions (trains, buses, flights) are as specific as the ladder's: read the top pages (`focus_excerpt`), apply `ladder.vague`/`off_route`/`table_sane` in `Cognition._finalize`, one retry. Live replay of PI-50 answered "5 to 55 trains, check RailYatri" without train names
- [x] PI-52 · (folded into PI-65/DP-8: planned turns skip the freshness/critic reruns, L tier first) Cost: the live PI-50 replay spent 20k + 60k Claude tokens on two travel questions (freshness/critic escalation). Keep L tier when the fetch already holds the answer

## Phase I6 - Brain decomposes work (chat c6ab9104553a, RCA docs/analysis/ANALYSIS-brain-decomposition-2026-10-08.md) - needs user go-ahead
- [x] PI-59 · Citations: stale `ui/dist` (built before the answer view) showed plain [1]; rebuilt. A tool name was cited as a source ("(Source: web_search, ...)" -> dead [1]): `freshness.source_url`/`source_line` cite only URLs, presenter drops non-URL sources · tests: test_freshness, test_presenter
Spec: docs/specs/SPEC-decompose.md (DP-1..DP-8). Order: PI-60 -> PI-61 -> PI-62 -> PI-63 -> PI-64 -> PI-65 -> PI-66 -> PI-67 -> PI-68 -> PI-69.
- [x] PI-60 · DP-1 `read_page` tool (READ, probe-gated, cites URL) · test: tests/test_read_page.py (fetch stub, focus, untrusted, no-network -> not registered)
- [x] PI-61 · DP-2 plan gate `planner.should_plan` · test: tests/test_planner.py gate set (15 no-plan, 10 plan)
- [x] PI-62 · DP-3 `TaskTree` + `planner.plan` (prompt `plan_tree.md`, L then H1 escalation, validation: ids/cycles/caps/done_when) · test: test_planner.py (valid tree, bad JSON twice -> H1, cycle rejected, caps)
- [x] PI-63 · DP-4 executor: ready nodes in parallel (max 3), bounded AgentLoop per node, findings+sources per node, empty never invented, cancel propagates · test: tests/test_tree_exec.py
- [x] PI-64 · DP-5 expansion (`plan_expand.md`) with depth/node/time caps, skipped nodes reported · test: test_tree_exec.py (stations -> per-station lookups; caps)
- [x] PI-65 · DP-6 synthesis (`synthesize.md`) + completeness gate + existing guards; wire into `_agent_chat` behind the gate; DP-8 skip freshness/critic reruns for planned turns · test: tests/test_decompose_chat.py replay of c6ab9104553a (scripted model): merged table cites 3+ stations, "could not fetch" with findings -> retry
- [x] PI-66 · DP-7 backend traceability: agent_run row kind chat + plan JSON, work row plan/step/progress, `meta.work`, status events, `meta.steps` per node · test: test_work.py (run row shows plan), test_decompose_chat.py (meta.work, meta.steps)
- [x] PI-67 · DP-7 UI: `WorkCard` forwards `plan` to `ProgressView`, `WorkItem.plan` type, regenerate types; no new component · test: WorkCard.test.tsx (plan checklist ticks), tsc + eslint
- [x] PI-68 · Regression: chat/ladder/freshness/cognition/work/presenter suites + full vitest; ruff on touched files
- [x] PI-69 · Live acceptance on scratch DB (backend-pi50): "kolkata to puri bus service?" -> "train?" lists trains from several Kolkata stations with cited rows; plan visible live in bubble + dock; cost (local/Claude tokens, seconds) recorded in PROGRESS

- [x] PI-70 · (done: names-only extraction for resolve steps, 4-word search retry, minor items (metro/halt/tram/suburban) dropped before fan-out; live: stations Dum Dum Junction, Kolkata, Majerhat - ranking by main terminal and alias reuse done 2026-10-08: `tree_exec.rank_items` merges alias children (Howrah / Howrah Junction (HWH)) and puts junction/terminal/central/international first so the node cap skips minor items)
- [x] PI-71 · (done: rolling worker pool instead of waves, 2 pages per leaf; live 'train?' 118 s, was 188-281 s; partial streaming done 2026-10-08: each finished lookup streams a 'Found so far' line as a partial delta that the final answer replaces; never saved). Rolling pool instead of waves, 2 pages per leaf, stream the partial table as leaves finish
- [x] PI-72 · (done: copied departs==arrives for 2+ items triggers one re-extraction on H1, `ladder.table_sane` ignores notes on times, gate keeps an untidy table rather than a raw dump; live: Arrives now n/a instead of copied)  Source quality: the extractor sometimes copies a time into both Departs and Arrives from a mixed page; consider H1 for synthesis of tables with >8 rows, or a per-row check against the page text

## Order
PI-33 (decisions, unblocks I2) -> PI-32, PI-30 -> PI-10, PI-11 -> PI-12, PI-13 -> PI-20..PI-23 -> PI-31 -> PI-40..PI-42 -> PI-43, PI-44.
