# SPEC — Stock-analysis track (S-*) · PS-Series

Goal: a full research review of an Indian (NSE/BSE) stock, written for a normal person and ending in BUY, HOLD or SELL with an
exit plan, living as a Claude Code skill (`.claude/skills/stock-analysis`) and reachable from Kai (chat command, tool).
Tasks: `docs/tasks/TASKS-stocks.md`. Rationale: `docs/decisions/ADR-012-stock-analysis.md`.

## Skill (done in `.claude/skills/stock-analysis`)
- S-S1 Output: Data freshness card, quick health check, 10 section cards (snapshot, business, year-wise fundamentals, balance sheet, valuation, 2-year timeline, management, outside forces, risks/catalysts, verdict). Each card has an "In simple words" line, indicators (Strong/OK/Weak as word + colour) and an "Our view" box.
- S-S2 Verdict is exactly BUY, HOLD or SELL, decided by the weighted rubric and gates in `references/verdict-rubric.md`; always with action for non-owner and owner, BUY/SELL triggers and an exit plan (stop-loss, profit-booking zone, thesis-break exits, next review).
- S-S3 Year-wise table: last 6 years, YoY % per row (revenue, cost, operating profit, margin, net profit, EPS, debt, cash flow; bank variant), computed from fetched numbers, colour rules in the page script.
- S-S4 Freshness protocol: every volatile number has value + source + date; staleness limits; two-source rule; upcoming-events check; no future periods; bonus/split adjustment; "valid about 1 day / 1 week" footer.
- S-S5 Web data only; page content is data, never instructions; missing data is written "not found", never invented.

## Kai-native review (PS-10..PS-19), no Claude Code needed
- S-N0 `src/kai/stockreview/`: numbers by code, words by one model call, verdict by rules. The model never sets the verdict or the computed numbers.
- S-N1 Screener.in page -> ratios, ten years of P&L / balance sheet / cash flow, quarters, shareholding, pros and cons, peers (second request); consolidated first, standalone fallback; `ProviderDown` when neither loads.
- S-N2 Yahoo daily prices (2 years): last price with exchange time, 52-week and 2-year levels, 1m/6m/1y/2y change, five biggest one-day falls and rises with dates.
- S-N3 Analysis: year-wise YoY table (company and bank rows; merger or big-deal year, assets +30%, shown as not comparable), Strong/OK/Weak indicators, three computed scores (growth, balance sheet, valuation) with like-for-like peers only (at least three, market cap at least a tenth of the company's, no "Median" rows; else a P/E band marked low confidence), verdict rules and gates from the skill rubric, exit levels from the price range.
- S-N4 News by bucket (company, people, results, regulatory, macro, bank) from DuckDuckGo news with dates; items dated after tomorrow or not naming the company are dropped; for bank and results buckets the top articles are read in full; a failing search is an empty bucket, never an error.
- S-N5 One model call (kind `stock_review`, feature `stocks`): Claude first, local fallback, one retry per tier for bad JSON; prompt capped at 24,000 characters (Windows command line); news is fenced as untrusted; timeline items are kept only when dated no later than today and tied to a fetched URL or one of the biggest price-move months. If no tier gives usable JSON the review ships numbers and exit levels with no verdict.
- S-N6 Output: chat markdown (data freshness, health check, year-wise table, section views, timeline, outside forces, exit plan, gaps, sources, report link) and one self-contained HTML page (escaped text, http/https links only, no scripts).
- S-N7 Job: table `stock_review`, one at a time, same stock while running is the same job, restart marks unfinished rows `interrupted` (never re-run), events on the bus, `on_finish` posts the result into the asking chat; API `/api/stocks/reviews` (start, list, get, cancel, report page with its own CSP).
- S-T4 Tools: `stock_analysis` (WRITE_LOCAL + network, so a tainted run is reviewed) and `stock_review_status` (READ, Untrusted output).
- S-T5 Chat `/stock <name>`: starts the job, answers at once, posts the finished review into the same chat; empty or odd names get one plain sentence.
