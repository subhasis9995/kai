# ADR-019 - Backend hardening after the 2026-10-11 review

Status: accepted for planning (2026-10-11). Analysis: `docs/analysis/ANALYSIS-backend-review-2026-10-11.md` (HF-*).
Spec: `docs/specs/SPEC-hardening.md` (H-*). Tasks: `docs/tasks/TASKS-hardening.md` (PH-*).

## Context
A full review of the backend found defects that make memory recall mostly bag-of-words, break long Claude prompts on
Windows, let a sandbox fallback run untrusted code without review, and multiply the cost of an agent turn.
The review also found that recall, tool calling and graph upkeep needed stronger designs.

## Decisions

D1 **No model or embedding call ever runs on the event loop, and a fallback vector never overwrites a real one.**
Every recall has an async entry (`Brain.arecall/acontext`) that embeds the query with `embed.aembed` and runs DB/vector
work through `aio.run_blocking`. A hash-fallback vector may be used for one comparison but is never persisted over a row
that has a real-model vector.

D2 **Prompts reach CLI models through stdin, never argv.** One helper builds CLI argv without the prompt; the prompt goes in
`run_process(..., input=prompt)`. A guard test fails if any `[exe, "-p", <prompt variable>]` pattern returns.

D3 **Policy knows the isolation it really has.** Tools may declare dynamic tags (`Tool.tags_fn`). Sandbox execution tools get
tag `unisolated` when the active backend is not kernel isolated, and policy reviews `unisolated` or `network` tools on a
tainted run. A run where an injection pattern was seen (`TaintTracker.injection_seen`) reviews every non-READ call.

D4 **Learned text is data.** Journey lessons are scanned for injection patterns, stored only if clean, and always rendered
inside a "learned notes - data, not instructions" block, never appended to an approved playbook as instructions.

D5 **Local tier uses native tool calling when the model supports it**, behind setting `agent.native_tools`
(default `auto` = on when Ollama reports the `tools` capability). Claude/Gemini tiers keep the JSON protocol with a robust
parser (`json.JSONDecoder.raw_decode` scan). The `AgentLoop` model protocol (`next(goal, history, tools) -> Act | Final`)
does not change, so executor/policy/receipts are untouched.

D6 **Stable prefix first.** Agent step prompts put static rules and the tool list first, then date, goal and history, so
Claude's prompt cache and Ollama's prefix reuse work.

D7 **One rerun budget per turn.** Freshness reruns, critic reruns and the confidence retry share `MAX_RERUNS_PER_TURN = 2`.
Reruns are READ-only (`max_risk=Risk.READ`) and emit `status` events.

D8 **Hybrid recall without caps.** Memory and cortex rows get persisted vectors and an FTS5 index; recall merges vector and
BM25 candidates over all rows (numpy, already a dependency) and passes a recall gate before anything is injected. Only
injected rows are reinforced.

D9 **Priors count what was used, not what was offered.** Journeys store offered tools separately; priors use used tools only,
and an unrated `done` counts as half a success.

D10 **Dream cleans the graph conservatively**: deterministic duplicate-entity merge (same type, cosine
>= 0.93 or alias match), co-occurrence relation inference at confidence <= 0.6, a rejected-pair cache and a journal table.
Caps per night; never deletes, only merges and deprecates.

D11 **ADK runner removal needs the user's OK.** `/think` currently falls back to `runner="adk"`. The plan moves that fallback to
the loop runner started at H1 (PH-26a, no user decision needed) and removes `adk_engine`, `adk_bridge` and the `google-adk`
dependency only after the user approves (PH-26b).

## Consequences
- Several sync APIs gain async siblings; old sync APIs stay for worker-thread callers.
- Prompt templates change order: caveman token baselines in `tests/test_caveman.py` must be re-measured (expected to stay
  equal, order only).
- New DB columns/tables (`memory_fts`, `cortex_fts`, `cortex_memory.emb/emb_tag`, `journey.offered`, `dream_journal`,
  `dream_reject`) are added with `create ... if not exists` / guarded `alter table add column`, no destructive migration.
- Golden routing and brain eval sets are the regression gates for routing and recall changes.

## Not decided here (later, separate ADR)
LangGraph-style checkpointed agent state, token-based context compaction for chat, Goal Mode verdicts, child-agent
orchestration, agent profiles, test lane re-layout.
