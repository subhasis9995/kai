# SPEC — Work tracking (W-*) · PW-Series

Goal: every long-running job is visible to the user from one place: that it is alive, which step it is on, how long it has run, and a way to cancel it.
Tasks: `docs/tasks/TASKS-work.md`. Prompted by `/stock reliance` (chat `72ccc786dc83`): 49 s of silence, then one long message.

- W-1 One board (`src/kai/work.py`): read-side providers over each source's own storage; no new tables. Sources: agent runs (browser, desktop, chat, plan, role), orchestrator tasks, delegate jobs, stock reviews, model downloads.
- W-2 Row shape: `source, kind, id, key, title, status (queued|running|waiting|done|failed|cancelled), step, progress (0..1 or null), started, updated, finished, session, link, cancel, steps[]`; typed as `WorkItem` in `src/kai/schemas.py` and generated into `ui/src/api/schema.ts`.
- W-3 `snapshot()` = every active row plus rows finished in the last 90 s (so "done" and "failed" are seen), active first, at most 40; one broken source never hides the others.
- W-4 Status honesty: `stalled` and `max_steps` runs are stopped, not running; a run waiting for an answer for more than 24 h is shown as cancelled ("no answer for 24 hours"); a chat, plan or role run waiting for approval is listed under `reviews`, not twice.
- W-5 API: `GET /api/work`, `GET /api/work/{source}/{id}`, `POST /api/work/{source}/{id}/cancel` (routed to the owning service; finished or unknown work is a typed 409 or 404). Push: `work` event from the `EventPump`; the dock's `/api/agent/activity` is built from the same board and gains `recent`.
- W-6 A chat is marked running while any of its jobs is.
- W-7 Guard: `tests/test_work.py::test_every_table_with_a_status_is_classified_as_tracked_or_not_a_job` fails when a new table with a `status` column is neither tracked nor listed as not-a-job, so a new background job cannot ship invisible.
- W-8 UI: the dock (`AgentDock`) shows each running job with step, live elapsed time, progress bar and Cancel, and a "Just finished" list; the Today strip uses the same list; chat cards: `ProgressView` and `WorkCard` for any job (message meta `work`), `StockReviewCard` for stock reviews (meta `stock_review`).
- W-9 Stock review progress: stages (finding the company, financials and prices, news, writing) with timestamps in a `steps` log, bar positions from `STEP_PROGRESS`, Cancel, a restart shown as "interrupted" with "Run it again".
- W-10 Stock result card: verdict hero with score ring (BUY green, HOLD amber, SELL red), freshness chips, health tiles (Strong/OK/Weak), heat-coloured year-by-year table, exit-plan price ladder, scorecard bars, timeline, outside forces, risks and catalysts, collapsed gaps and sources, Open full report, Copy summary. The chat text is a short summary.
