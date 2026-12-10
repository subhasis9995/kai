# TASKS - review fixes (PRF-*) - 2026-11-30

Source: `docs/analysis/ANALYSIS-ui-and-brain-review-2026-11-30.md` (UI-1..12, page changes, AG-1..20).
Plan: five parallel streams (S1-S5, each its own branch/worktree), then Phase 2 (wire the runtime), then Phase 3 (merge, docs).

**Pass rules (user, 2026-11-30):** code only, run nothing (no app, pytest, vitest, tsc, ruff). The user tests by hand.
Update tests that pin old behaviour and the guard tests by reading them; add cheap tests; never block on tests.
This overrides the TDD step of the resume protocol for this pass.

**Guards to keep green by reading:** `tests/test_one_door.py` (ALLOW entry for every new executor/registry/LLM caller;
`agent_runner.py` currently missing), `tests/test_debt_ratchet.py` (310 `@aio.dual`, 380 `except Exception`; tree is likely at
381, so end each stream net zero or lower), `tests/test_work.py` (classify new `status` tables), new tools need a catalog card in
`onebrain/catalog.py` and rows in `tests/golden/routing*.jsonl`.

## Shared contracts
- Tokens (S1 defines, S2 uses): keep `bg, panel, fg, muted, line, line-subtle, accent, accent-hover, accent-subtle, accent-fg,
  ok, warn, bad, *-subtle, side-*, code*`; add `surface-2, surface-3, ok-fg, warn-fg, bad-fg, accent-glow, cat-1..cat-8`.
  Theme via `<html data-theme="light|dark">`; no attribute = follow system.
- UI primitives (S2 creates): `components/ui/page.tsx` `Page({title, subtitle?, actions?, width?: 'read'|'wide'|'full', children})`;
  `states.tsx` `Skeleton({variant:'line'|'card'|'tile', count?})`, `Empty({icon?, title, hint?, action?, secondary?})` (old props still work);
  `components/ui/menu.tsx` `Menu({label, items:[{label, onSelect, danger?, icon?}], trigger?})`.
- S1 exports `buttonClass(variant?, size?)` from `components/ui/button.tsx`. Until merged, S2 marks spots `// TODO(S1 buttonClass)`.
- Loop context (S3 builds, S4 calls): `AgentLoop.run(..., pinned: list[str] | None = None)`; pinned lines are never compacted
  or evicted; only step lines are compacted.
- Critic (S3 changes, S4 calls): `metacognition` critique entry point gets `used_tools: bool = True`; cognition skips the LLM
  critic for STABLE answers with no tool use.
- Run status: `runs.RunStatus` closed set; `work._RUN_STATUS` covers it; unknown -> `failed`. Chat writes `error`, never `failed`.
- `agent_run` new columns (S3 adds in `runs.py`, S4 fills): `tools_json, playbook, convo_ref, ctx_json, steps_used, journey_id, reason`.
- Correlation id: `turn_id`/`run_id` ContextVar in `log.py` beside `_cid` (S4).

## Phase 1
| ID | Stream | Task | Status |
|---|---|---|---|
| PRF-01 | S1 | Token sheet, contrast pairs, type/radius/elevation/motion, theme toggle (UI-1,2,3) | [x] |
| PRF-02 | S1 | Primitives restyle: no offset shadows, Badge, primary follows accent, `buttonClass` (UI-4,6) | [x] |
| PRF-03 | S1 | Shell/Sidebar/AgentDock: tokens, calm active state, aria-expanded, focus tooltip, still idle dot, phone top bar, Browser in nav, neutral md h3 (UI-5,7,12) | [x] |
| PRF-10 | S2 | `Page`, `Skeleton`, `Empty`, `Menu`, ErrorState copy | [x] |
| PRF-11 | S2 | All routes on `Page`/`Skeleton`; focus rings; cat tokens; 12 px floor (UI-8,10,11) | [x] |
| PRF-12 | S2 | Chat polish (dialogs, row menu, meta row, step line, attached work, reading column) (UI-9) | [x] |
| PRF-13 | S2 | Today command centre; IdeaCard quote | [x] |
| PRF-14 | S2 | Settings rail; Browser layout; Study list; Research rail/stepper; Notes; Goals; Mail split; Diagram theme | [x] |
| PRF-20 | S3 | AG-1 loop side: `pinned=`, ContextCompactor rewrite as default compactor | [x] |
| PRF-21 | S3 | AG-2 tool cache fix + `tool_output` READ tool | [x] |
| PRF-22 | S3 | AG-3 RunStatus, work board mapping, stalled handling, dream | [x] |
| PRF-23 | S3 | AG-4 critic gate | [x] |
| PRF-24 | S3 | AG-7 `memory_promote` through executor | [x] |
| PRF-25 | S3 | AG-8 scope enforcement in executor (`Ctx.scope`, risk_ceiling) | [x] |
| PRF-26 | S3 | AG-9 tool timeouts + retry; AG-10 tree `expanding`; AG-14 (own files); AG-17 tool order; new `agent_run` columns | [x] |
| PRF-30 | S4 | AG-1 caller side (pinned), AG-5 chat summary | [x] |
| PRF-31 | S4 | AG-6 save resume state, CAS to running, finish journey | [x] |
| PRF-32 | S4 | AG-11 correlation id, usage.cid, journey cost | [x] |
| PRF-33 | S4 | AG-12 evidence reuse; AG-13 catalog SWR; AG-14 (own files) | [x] |
| PRF-34 | S4 | AG-15 reflection on corrections, lesson ageing; AG-16 outcome after finalize | [x] |
| PRF-35 | S4 | AG-18 SQL graph frontier; AG-19 paraphrase eval + semantic floor; AG-20 understand confidence | [x] |
| PRF-40 | S5 | agent_steps in main Store, async-safe | [x] |
| PRF-41 | S5 | AgentRunner run/resume correct (resolve, taint, ctx, pinned, step index, budget) | [x] |
| PRF-42 | S5 | BarrierManager + MultiAgentDelegator + Scratchpad correctness | [x] |

## Phase 2 (after S3, S4, S5 merged)
| PRF-50 | Chat, browser, desktop resume through AgentRunner (completes AG-6, AG-8) | [x] |
|---|---|---|
| PRF-51 | TreeRunner barrier progress; WRITE_LOCAL leaves via MultiAgentDelegator + one review card | [x] |
| PRF-52 | decompose uses AgentScope on Ctx; catalog card scope passed to loop | [x] |

## Phase 3
| PRF-60 | Merge S1, S2, S5, S3, S4, Phase 2; resolve TODO(S1 buttonClass) | [x] (merged, nothing run) |
|---|---|---|
| PRF-62 | Gap fixes: finalize continued chat answers; settle the open browser step on a budget stop | [x] |
| PRF-61 | Docs: PROGRESS, ADR-020 addendum, CLAUDE.md track line, `docs/guides/manual-test-review-fixes.md` | [x] |
