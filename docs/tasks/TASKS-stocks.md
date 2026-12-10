# TASKS — Stock-analysis Track (PS-Series)

Same protocol as `TASKS.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; strict TDD;
log to `PROGRESS.md`; update `NEXT`).
Specs: `docs/specs/SPEC-stocks.md`. Rationale: `docs/decisions/ADR-012-stock-analysis.md` (amended 2026-10-07: Kai-native).

## Definition of Done for EVERY task here
- Strict TDD: failing test, then code, then green, then `[x]` here, then a `PROGRESS.md` line, then `NEXT`.
- Every model call goes through the gateway (ledger, audit, breaker, budgets); web content is fenced as untrusted data and escaped on output.
- A capability that cannot really work is NOT registered; a part that is missing is written on the page as "not found", never guessed.
- Zero new ruff findings in touched files; `src/tools/verify_progress.py` green.

## Skill for use inside Claude (kept; Kai does not depend on it)
- [x] PS-00 · Skill, rubric, framework, sources and two worked example pages (company, bank) · spec: S-S1..S-S5 · NOTE: `.claude/skills/stock-analysis/SKILL.md`, examples `.claude/skills/stock-analysis/references/example-nonfinancial.html` and `.claude/skills/stock-analysis/references/example-bank.html`
- [x] PS-01 · Delegate `research` mode (web tools, no shell or edits, WRITE_LOCAL risk); built first for the skill route, still available · NOTE: `tests/test_delegate_research.py::test_research_mode_adds_web_tools_and_still_denies_writes_and_shell`, `src/backend/kai/delegate.py`

## Kai-native review (works with no Claude Code, no skill folder, no delegate permission)
- [x] PS-10 · Package `src/backend/kai/stockreview/` and decision to build it inside Kai · spec: S-N0 · NOTE: `src/backend/kai/stockreview/__init__.py`, ADR-012 amendment
- [x] PS-11 · Screener.in page parser: ratios, 10y P&L/balance sheet/cash flow, quarters, shareholding, pros/cons, peers (second request) · spec: S-N1 · NOTE: `tests/test_stockreview_screener.py::test_annual_series_are_aligned_with_periods_and_ttm_is_kept_apart`, `src/backend/kai/stockreview/screener.py`
- [x] PS-12 · Yahoo daily prices: levels, changes, biggest one-day moves with dates · spec: S-N2 · NOTE: `tests/test_stockreview_prices.py::test_the_biggest_one_day_moves_are_found_with_their_dates`, `src/backend/kai/stockreview/prices.py`
- [x] PS-13 · Deterministic analysis: year-wise % table with merger-year handling, plain indicators, three computed scores, like-for-like peers, BUY/HOLD/SELL rules and gates, exit levels · spec: S-N3 · NOTE: `tests/test_stockreview_analysis.py::test_verdict_follows_the_rubric`, `src/backend/kai/stockreview/analysis.py`
- [x] PS-14 · Dated news by bucket: future-dated items dropped, items that do not name the company dropped, key articles read in full · spec: S-N4 · NOTE: `tests/test_stockreview_news.py::test_news_that_does_not_name_the_company_is_dropped_but_macro_news_is_kept`, `src/backend/kai/stockreview/news.py`
- [x] PS-15 · Research run: one model call for the words (Claude first, local fallback), untrusted fences, prompt sized for the Windows command line, timeline validated, honest when the model fails · spec: S-N5 · NOTE: `tests/test_stockreview_research.py::test_the_model_cannot_set_the_verdict_or_the_numbers`, `src/backend/kai/stockreview/research.py`, `src/ai/prompts/claude.stock_review.md`
- [x] PS-16 · Renderers: chat markdown and a self-contained escaped HTML page · spec: S-N6 · NOTE: `tests/test_stockreview_report.py::test_model_text_is_escaped_in_the_page_and_links_cannot_run_code`, `src/backend/kai/stockreview/report.py`
- [x] PS-17 · Durable background job, one at a time, same stock asked twice is one job, restart-safe, HTTP API with a locked-down report page · spec: S-N7 · NOTE: `tests/test_stockreview_service.py::test_a_restart_marks_unfinished_reviews_interrupted_and_never_reruns_them`, `src/backend/kai/stockreview/service.py`
- [x] PS-18 · `/stock <name>` in chat, result posted back into the same chat, tools `stock_analysis` and `stock_review_status`, wiring in services/webapp, composer menu entry · spec: S-T4, S-T5 · NOTE: `tests/test_stocks.py::test_stock_command_starts_a_review_and_the_result_is_posted_back_into_the_same_chat`, `src/backend/kai/stocks.py`
- [x] PS-19 · Live check on the real app with the real sites and model (HDFC Bank, Reliance): done, HOLD for both, about one minute each · NOTE: results in `docs/tasks/PROGRESS.md`; paid acceptance test file `tests/test_live_stocks.py` is left from the skill route and is not run
- [ ] PS-20 · Bad-loan (NPA), margin and capital figures for banks are still not found automatically (Screener hides them, news rarely carries them): read the bank's results press release
- [x] PS-21 · A rendered "stock card" in the chat UI instead of long markdown, with the verdict as a badge · NOTE: done in the work-tracking track, `src/ui/src/features/stocks/StockCard.tsx`, `src/ui/src/features/stocks/StockCard.test.tsx`
- [ ] PS-22 · Watchlist and scheduled re-checks (price-level alerts, results-date reminders) through the scheduler
- [ ] PS-23 · Natural-language routing: "should I buy Reliance" in chat offers the review
- [ ] PS-24 · Own 5-year average P/E from yearly EPS and year-end prices
