# ADR-012 — Stock analysis as a Claude Code skill, reached from Kai

Status: ACCEPTED (2026-10-07), D2 superseded the same day (see Amendment)

## Context
The user wanted a deep review of Indian stocks (fundamentals, balance sheet, 2-year news, management, global events, verdict) in
plain language. Everything needs live web research and long-horizon reasoning, which is tier H1 (ADR-008 D1), and the expansion
track already runs the user's own `claude` CLI as a budgeted background delegate (ADR-009).

## Decisions
- D1 The analysis is a Claude Code skill (`SKILL.md` + references), not Python. It is usable from Claude directly and from Kai. Reason: the work is research and writing; the product value is in the prompt, rubric and page, which a skill versions as plain files.
- D2 Kai reaches it through the delegate with a new `research` mode (read-only files + web search + page fetch + the Skill tool). Not `plan` (no web) and not `edit`/`shell` (not needed, higher risk).
- D3 Web content is data. The mode has no shell and no write tools, the result comes back as Untrusted, and the tool is WRITE_LOCAL + network so a tainted run needs a review before it can spend.
- D4 The only user text in the prompt is a sanitised symbol or name (`stocks.clean_symbol`).
- D5 No live price feed and no broker data in v1: numbers come from the web with dates, and the skill's freshness protocol states how old each one is. A free-API helper (for example yfinance) is a later option, not part of this ADR.
- D6 The verdict is BUY, HOLD or SELL only, with an exit plan; it is a research aid and every page says it is not licensed advice.

## Consequences
- Each review costs real money (about USD 1-3); it is capped by `stocks.budget_usd` and the delegate caps and is in the usage ledger.
- Quality depends on web access and source availability; gaps are written on the page.

## Amendment (2026-10-07): Kai-native
The delegate route needed a `claude` CLI, an installed project skill and an allowed folder, and stopped at "no delegate directories are allowed" on first use.
- D2 is replaced: Kai runs the review itself (`src/kai/stockreview/`): Screener.in and Yahoo for numbers, DuckDuckGo news for dated events, one gateway model call (Claude first, local fallback) for the words, rules for the verdict.
- Why code does the numbers: the year-wise percentages, indicators, scores, gates and exit levels are arithmetic and must be repeatable; the model is only asked for what needs judgement and cannot set the verdict.
- The delegate `research` mode and the Claude skill stay (useful inside Claude); Kai does not depend on either.
- Known limits: bank bad-loan figures are not on Screener's public page and rarely in news; search-engine dates can be wrong (future-dated items are dropped, the timeline is validated); a Claude CLI prompt is capped at 24,000 characters on Windows.
