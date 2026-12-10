# TASKS - chat health (PCH-*) - 2026-11-30

Source: chat review 2026-11-30 (plan: titles, memory/compaction, follow-ups, tool exposure, host computer access).
Gaps referenced as A1..A16 (chat), B1..B6 (computer), G1..G8 (tool exposure); see `docs/analysis/ANALYSIS-chat-health-2026-11-30.md`.
Decision for host access: `docs/decisions/ADR-021-host-hands.md`.

| ID | Task | Gaps | Status |
|---|---|---|---|
| PCH-01a | Host command classifier `kai/host/classify.py` (READ / WRITE_LOCAL / DESTRUCTIVE / DENY), table tests | B1 | [x] |
| PCH-01b | `host_query` + `host_shell` + `host_fs_*` tools (real PC, PowerShell by temp file, untrusted output, recycle-bin delete, elevation as review), setting `computer.host_access`, probe | B1,B5 | [x] |
| PCH-01c | Routing: `computer` meaning in `personal`/`action` intents, `host_query`/`host_shell` cards (one family), `/pc` `/computer`, prompts, THINK_TOOLS, golden rows | B2,B3,B4 | [x] |
| PCH-02 | `code_task` honest (host-wired, NON_TOOL); dead tool names fixed (skills, roles); production catalog-coverage guard test | G1,G5,G6,G8 | [x] |
| PCH-03 | Cards for 16 uncarded user tools; `LOOP_ONLY` for family parts; skill `triggers:`; triggers for doc_list/doc_read_text; trigger safety net (no toolless reply/ladder when a real tool's trigger matched) | G2,G3,G4 | [x] |
| PCH-04 | `Store.patch_session_state` atomic merge; every chat working-memory write uses it | A6 | [x] |
| PCH-05 | `chat_context.py`: per-message head+tail cut, 6000-char history budget, no summary blind spot | A5,A7,A8 | [x] |
| PCH-06 | Dynamic chat titles (kind `title` -> router role, background, every 6 turns, user lock, slash strip, `Main conversation` too) + `chat_session_updated` event + UI invalidation | A1-A4 | [x] |
| PCH-07 | Job follow-ups: `last_job_ref` on every job message, stock follow-up focus (grounded on the report), research questions without the freshness cutoff, this chat's job first for "is it done?", job status in history | A11,A13,A14,A16 | [x] |
| PCH-08 | Chat topic and rolling summary written as cortex episodes | A10 | [x] |
| PCH-09 | Full pytest + UI build/test; manual checks [USER] | - | [~] |

## As built / deviations
- No separate `computer_run` agent card: the `host_query`/`host_shell` cards plus a family pin (`brain.AGENT_TOOLS`, `selector.FAMILY`) do the job.
- `code_task` stays the chat task path (proposal shape); it is not a registry tool, so it is `NON_TOOL` and wired by services.
- A9 (summary model call inline) is only reduced: the summary is rewritten every 6 messages that leave the window; in between, those
  messages go in verbatim. Not moved to the background.
- Not done (follow-up): PI-12 `last_entities` (still missing; `last_job_ref` covers jobs), job focus for `/search`-hinted messages (A15),
  blog content Q&A, answers to the memory Learner (deliberately skipped: the learner extracts facts about the user from user text, and
  assistant answers would pollute it).
- Pre-existing failures found while testing, not caused by this track: `tests/test_caveman.py` prompt-token budget (9166 > 8188 before
  this change, 9438 after), `tests/test_work.py` (`cortex_memory` table not classified; `review` status literal in `_chat_answer.py`
  and `desktop/runs.py`), `tests/test_freshness_brain.py` two finalize cases. Fixed in passing: a raw newline in `tests/test_cognition.py`,
  stale `Decomposer.stream` fakes in `tests/test_thinker_chat.py`.
