# TASKS - core thinking model (PT-*)

Spec TH-* in `docs/specs/SPEC-thinker.md`; ADR-014; review in `docs/analysis/ANALYSIS-chat-brain-architecture-2026-10-08.md`. Order PT-01 -> PT-10.

- [x] PT-01 · TH-1 `understand.py` + `src/ai/prompts/understand.md`: Understanding, rule skip, model call, safety nets, fallback · tests/test_understand.py
- [x] PT-02 · TH-2 wire into `_dispatch` (replaces `route` + `turn_intent` call + gate), intent task/multi/direct, `/think /brain /react` force plan · tests/test_thinker_chat.py
- [x] PT-03 · TH-3 `Cognition.stream(live=)` + `_stream_cognition(live=, meta_extra=)` · tests in test_freshness_chat.py
- [x] PT-04 · TH-4 planner: `tool` kind, `tools` field, catalog + user brief in the plan prompt, validation · tests in test_planner.py
- [x] PT-05 · TH-5 tool-node leaf in `decompose` · tests in test_decompose.py
- [x] PT-06 · TH-4 context brief (`Cognition._assemble_context`) into the plan call; wiring in webapp
- [x] PT-07 · TH-6 trace: `meta.understood`, first Reasoning-steps line, status line · tests
- [x] PT-08 · Regression: chat/ladder/freshness/cognition/work/presenter suites, golden intents, ruff, UI vitest/tsc
- [x] PT-09 · Live acceptance on scratch DB: follow-up chain, list/route question, comparison, personal-memory question, stable fact, greeting; record seconds + tokens
- [x] PT-10 · Full Python suite; docs (CLAUDE.md pointer, PROGRESS)
- [x] PT-11 · (done: (a) `render_tools` one line per tool (12.0k chars for 101 tools, was 20.1k), `LLMActionModel(max_prompt_chars=)` + `fit()` keep the local prompt under `llm.LOCAL_PROMPT_CHARS` (date line and newest RESULT kept); (b) copied-time re-read on L then blanked to n/a, missing gap line added in code, untidy table kept without an H1 retry, tool-step escalation counts against the cap, cap 3 -> 2; (c) ladder, fallback and plain replies carry `meta.understood` + the Understood line) Follow-ups found live: (a) the tool-calling brain overflowed the 8192-token context after `fetch_web_page` ("usd to inr rate": PROVIDER_DOWN, the ladder fallback saved it) - cap observations/history for the loop; (b) plans still spend Claude tokens (train chain 35 k ext after the 3-call cap; bus 12 k) - find which calls need H1; (c) ladder/plain-reply paths carry no `meta.understood` line
- [x] PT-12 · (done: `then` in the plan JSON / a write-kind node -> `Tree.action`, never a node; synthesis told it has not run; trace line '→ Then: ...'; after the answer `_run_plan_action` runs it in the Cognition loop with the action as goal and the findings as an untrusted, tainting observation, so the executor's review asks for approval) Write-capable plans (ADR-014 #3 is read-only today): a plan that ends in "reply to that mail" should hand a prepared action to the loop/executor for approval
