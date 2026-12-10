# TASKS — Work tracking (PW-Series)

Same protocol as `TASKS.md`. Spec: `docs/specs/SPEC-work.md`. The dock (`src/ui/src/components/AgentDock.tsx`) already existed, so it was extended instead of adding a new tray.

- [x] PW-01 · Work board: normalised rows for runs, tasks, delegate jobs, stock reviews, downloads; recent window; cancel routing · spec: W-1..W-4 · NOTE: `tests/test_work.py::test_snapshot_keeps_active_rows_and_only_recent_finished_ones`, `src/backend/kai/work.py`
- [x] PW-02 · `/api/work`, `work` event, `WorkItem` schema and generated types, chat session running flag · spec: W-5, W-6 · NOTE: `tests/test_work.py::test_the_activity_dock_lists_a_running_stock_review_with_its_step_and_the_api_can_cancel_it`, `src/backend/kai/schemas.py`
- [x] PW-03 · Guard test for new job tables, dock built from the board with `recent`, status fixes · spec: W-4, W-7 · NOTE: `tests/test_work.py::test_every_table_with_a_status_is_classified_as_tracked_or_not_a_job`
- [x] PW-04 · Stock review steps log and progress map · spec: W-9 · NOTE: `tests/test_stockreview_service.py::test_progress_steps_are_stored_and_published`, `src/backend/kai/stockreview/service.py`
- [x] PW-05 · Frontend: `useWork`, `ProgressView` and `WorkCard`, dock rows with Cancel and elapsed time, Today strip on the board, `work` SSE handler · spec: W-8 · NOTE: `src/ui/src/features/work/WorkCard.test.tsx`, `src/ui/src/features/work/WorkCard.tsx`, `src/ui/src/components/AgentDock.tsx`
- [x] PW-06 · `StockReviewCard`: live stages, cancel, interrupted or failed with retry, colour-coded result card, price ladder, copy summary, clickable report link in markdown · spec: W-9, W-10 · NOTE: `src/ui/src/features/stocks/StockCard.test.tsx`, `src/ui/src/features/stocks/StockCard.tsx`, `src/ui/src/lib/markdown.tsx`
- [x] PW-07 · Fixes from the log: people-news filter, an empty bucket is amber (not "provisional"), short chat summary, profit zone capped near the price · NOTE: `tests/test_stockreview_news.py::test_people_news_is_kept_when_it_names_a_role_even_if_it_never_says_the_company`, `tests/test_stockreview_analysis.py::test_exit_profit_zone_is_capped_when_the_old_high_is_far_above_the_price`
- [x] PW-08 · Live check in the browser pane: running card with stages, dock row, cancel, finished card, dark mode and phone width · NOTE: results in `docs/tasks/PROGRESS.md`
- [ ] PW-09 · Use the same step and elapsed card in chat for delegate jobs, browser runs and tasks where they have their own richer cards (they already appear in the dock and the Today strip)
- [ ] PW-10 · Align the standalone HTML report page (`src/backend/kai/stockreview/report.py`) with the new card look (verdict hero, price ladder)
- [ ] PW-11 · Provider for scheduler routine runs (`routine_run`) if they turn out to be long
