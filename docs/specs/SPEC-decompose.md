# SPEC — Brain decomposes work (DP-*)

Track: chat-intelligence Phase I6. RCA: `docs/analysis/ANALYSIS-brain-decomposition-2026-10-08.md`. Tasks: `docs/tasks/TASKS-chatintel.md` (PI-60..PI-69).
Reported chat: `c6ab9104553a`. The question "train?" (Kolkata to Puri) should be handled in four stages: find Kolkata's stations, then look up trains to Puri from each station, then merge the results into one table, then cite each row.

## DP-1 Evidence: `read_page` tool
- `read_page(url, focus?)` is a Risk.READ tool. It wraps `tools.fetch_page` and `tools.focus_excerpt` and returns at most 2800 characters, marked untrusted.
- It is registered next to `web_search` (`search.register_search_tool`). No registration probe: a failed fetch raises the typed error per call, so the brain reports it instead of guessing.
- The result includes the URL, so `freshness.source_url` can cite it.

## DP-2 Plan gate
- `planner.should_plan(question, history) -> bool`. Rules come first:
  - plan when the question asks for a list or set (trains, buses, flights, options, compare, "best", "all"), names several entities, involves a route or place, or contains "and"/"vs" between two asks;
  - skip for small talk, one-fact questions, slash commands and task-board questions.
- Rules only for now; an L-model verdict for unsure cases is deferred (no evidence it is needed).
- The gate is fixed by a test set: 15 questions that must not plan and 10 that must.

## DP-3 TaskTree
```
Node {id: "n1", question: str, kind: resolve|lookup|compare|compute|ask_user, depends_on: [id], done_when: str,
      status: todo|running|done|empty|failed|skipped, finding: str, sources: [{url,title}], parent: id|null, depth: int}
Tree {goal: str, nodes: [Node], budget: {max_nodes: 8, max_depth: 2, max_seconds: 150, max_ext_tokens: 15000}}
```
- `planner.plan(question, context) -> Tree` makes one call. It starts on the L tier with the `plan_tree` prompt and few-shot examples of the generic "resolve, then fan out" pattern (place gives stations/airports/bus stands; product gives variants; person gives roles; topic gives sub-topics).
- It escalates to H1 when L returns invalid JSON twice, a single node for a question the gate said needs a plan, or a cycle in `depends_on` (ADR-008 D1: planning is H1 work, so start at L and escalate on evidence).
- The JSON is validated: ids are unique, there are no cycles, the limits are respected, and every node has a `done_when`.

## DP-4 Execute leaves
- A node is ready when all of its `depends_on` nodes are done or empty. Ready nodes run in parallel, at most 3 at a time. Normalisation in `parse_tree`: the last merge step waits for every other step; "which/what ... stations/airports/..." questions are `resolve` even if the model said `lookup`.
- A `lookup`/`resolve` node is a fixed pipeline, not a free loop: `web_search` (the question; if nothing comes back, its key words) -> `read_page` on the top 3 hits (parallel; snippets if no page opens) -> one L `tree_extract` call. Every fetch goes through the executor (policy, audit, taint). Reason: a free `AgentLoop` on the local model re-read the same page until its 4 steps ran out (live run), while the pipeline always ends in facts or an honest NOT FOUND.
- The result becomes `finding` (at most 700 characters) and `sources` (URLs the finding cites, else the pages read). A node with no result is marked `empty`; a missing single detail is written `n/a`, never invented.
- `compare`/`compute` nodes are one tool-less `tree_merge` call over their dependencies' findings.
- Cancelling the run cancels every running node.

## DP-5 Expand
- After a `resolve` node finishes, one L call with the `plan_expand` prompt may add child nodes, for example one lookup per station found.
- Children inherit `depth+1` and the parent's `done_when` context.
- The node, depth and time limits are enforced in code. When a limit is hit, the remaining work is listed as `skipped`, with the reason.

## DP-6 Synthesis + completeness gate
- One `synthesize` call writes the answer from the goal and every node's finding and sources, using numbered `[n]` citations that map to `meta.sources`.
- The tier is L; H1 is used only when more than 6 nodes found something, or when the L answer fails the gate (one retry, told what was wrong). If both fail, the findings themselves are listed.
- Gate: every leaf that is `done` contributes, or is named. Every leaf that is `empty` or `failed` is stated plainly ("No direct trains found from Shalimar"). A reply that says "could not fetch" while any node has a finding fails the gate and is retried once.
- The existing gates still run afterwards: the freshness guard, the critic, `ladder.vague`/`off_route`/`table_sane`, and the presenter, which picks the format.

## DP-7 Traceability in the UI (existing components only)
- **Persisted run:** a planned turn creates an `agent_run` row (`kind="chat"`, `RunStore`), so the work board's `run_rows` shows it automatically in the dock and the Today strip, with Cancel. A new `plan` JSON column (or a `plan` key in the existing JSON) holds the tree.
- **Work row:** `work.row(..., plan=[labels], step=current label, progress=done/total)`. The label is the node question, with `↳ ` before a child.
- **Chat bubble while running:** the stream sends a `plan` event `{work: {source: "runs", id}}`; `useChat` keeps it as `livePlan` and `ChatPanel` renders the existing `WorkCard` in the streaming bubble. `WorkCard` passes `plan`/`plan_status`/`steps` from the work item to `ProgressView` (checklist mode, extended with an optional per-item `planStatus` because items finish out of order and in parallel: tick, spinner, "nothing found", elapsed time per item).
- **Live line:** `status` stream events read "Step 2/6: trains from Sealdah to Puri". `useChat` already shows them.
- **After the answer:** `meta.steps` holds one line per node: `✓ Find stations in Kolkata → Howrah, Sealdah, Santragachi, Shalimar [1]`, `∅ Trains from Shalimar → none found`. The "Reasoning steps (n)" collapsible already renders these.
- No new React component. Frontend changes: `ProgressView` `planStatus`, `WorkCard` forwarding `plan`, `plan` stream event in `chatStream`/`useChat`/`ChatPanel`, `WorkItem.plan`/`plan_status` (generated types). The saved reply carries `meta.plan_run` (not `meta.work`): the work board forgets a run after about 90 seconds, so a persistent card would turn into "finished a while ago"; the trace after the answer is `meta.steps`.

## DP-8 Cost and limits
- Every call goes through the gateway (usage ledger, A-U).
- Defaults: L for planning, expansion, leaves and simple synthesis; H1 only on the escalation rules above.
- `max_ext_tokens` stops further H1 use in the run, and the reply says it stopped early.
- Fixes PI-52 at the same time: the freshness/critic retries in `_finalize` are skipped for planned turns, because the completeness gate replaces them.
