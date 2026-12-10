# TASKS — Personal assistant (P16–P23)
Same protocol as TASKS.md (`[ ]` `[~]` `[x]` `[!]`, TDD, log to PROGRESS.md). Specs in `docs/specs/SPEC-assistant.md`.
Order is fixed. P16 first: nothing calls an external LLM before it is metered.

## Definition of done for EVERY task in P16+ (A-X, non-negotiable)
Uses `kai.log` (structured logger), raises/returns `AppError` codes (no bare `except Exception: pass`, no silent `return []`), emits audit events for every external call / write / scheduled run, has a failure-path test (provider down, timeout, bad JSON, budget stop), and a degraded-mode result the user can see.

## P16 Foundation: logging, audit, errors, LLM gateway, usage ledger (A-X, A-U)
- [x] P16-01 · `log.py`: structured JSON logger, rotating files in `data/logs/`, correlation id (request/job/task), redaction of secrets/tokens/personal text at INFO · spec: A-X1 · test: tests/test_log.py
- [x] P16-02 · `errors.py`: AppError hierarchy + stable codes (PROVIDER_DOWN, TIMEOUT, BAD_OUTPUT, BUDGET_STOP, NO_SOURCES, VALIDATION...), `Result` type, API exception handler -> `{error:{code,message,hint}}`, UI toast mapping · spec: A-X2 · test: tests/test_errors.py
- [x] P16-03 · `audit` table + `audit.record()` (ts, actor, action, target, outcome, error_code, latency_ms, size/meta only, no arg values); audit failure is logged and swallowed; retention setting; no update/delete API · spec: A-X3 · test: tests/test_audit.py
- [x] P16-04 · Audit + log sweep of existing code: replace the 20 `except Exception` sites (chat, search, llm, worker, orchestrator, downloads, models_api, llama_server, hardware, claude_llm) with typed handling + log + audit; `search.py` stops silently returning [] (returns Result with reason) · deps: P16-01..03 · spec: A-X2, A-X4 · test: tests/test_error_paths.py
- [x] P16-05 · `gateway_llm.py` single LLM entry (`ask(role, prompt, ref)`): per-role provider routing, timeout, retry w/ backoff, circuit breaker (fail-fast when a provider is down), optional LRU cache for deterministic prompts, emits log+audit+usage · deps: P16-01..03 · spec: A-X5 · test: tests/test_gateway_llm.py
- [x] P16-06 · `usage` table + UsageLedger.record/summary (day, month, by provider/role/feature) called only from gateway · deps: P16-05 · spec: A-U1 · test: tests/test_usage.py
- [x] P16-07 · Claude CLI adapter parses json usage/cost; estimate fallback flagged · deps: P16-06 · spec: A-U2 · test: tests/test_claude_usage.py
- [x] P16-08 · Daily/monthly external caps, warn 80%, hard stop 100%; task budgets read ledger · deps: P16-07 · spec: A-U3 · test: tests/test_budget_ledger.py
- [x] P16-09 · /api/usage + /api/audit (read-only, filter) + header meter + Usage page + Audit/Log viewer page · deps: P16-08 · spec: A-U4, A-X3 · test: tests/test_usage_api.py
- [x] P16-11 · `src/ai/prompts/` loader + move existing prompt strings (llm.py SYSTEM) into versioned files + golden tests · spec: A-X9 · test: tests/test_prompts.py
- [x] P16-12 · `notify()` sink interface (in-app card, tray toast; others pluggable) · spec: A-X10 · test: tests/test_notify.py
- [x] P16-10 · `/api/health` + Diagnostics page (providers, breaker states, scheduler, last errors) · deps: P16-05 · spec: A-X6 · test: tests/test_health.py

## P17 Profile (A-P)
- [x] P17-01 · Profile model in settings (name, city, state, country, tz, langs en/bn, interests, topics, brief time, tone) · spec: A-P1 · test: tests/test_profile.py
- [x] P17-02 · Profile API + Settings -> Profile UI · deps: P17-01 · spec: A-P1 · test: tests/test_profile_api.py
- [x] P17-03 · Language handling en/bn in prompts · deps: P17-01 · spec: A-P2 · test: tests/test_profile.py

## P18 Answer ladder (A-L) — fixes "cannot answer"
- [x] P18-01 · Tools: web_search (Result type, parallel multi-query, rate-limit backoff), fetch_page + readability extract (trafilatura), weather; each audited · spec: A-L4, A-X · test: tests/test_tools.py
- [x] P18-02 · Query-writer prompt (injects today's date + profile city) and local self-assessed answer (confidence/needs_web/needs_expert) + time-sensitive forcing · spec: A-L1, A-L2 · test: tests/test_ladder.py
- [x] P18-03 · Web tier: parallel sources, reflect-on-gaps loop (max 2 extra queries), dedup, evidence -> cited answer, agreement across sources noted · deps: P18-01, P18-02 · spec: A-L1 · test: tests/test_ladder.py
- [x] P18-04 · Claude tier via metered adapter; budget-block message; "think harder" · deps: P16-08, P18-03 · spec: A-L1, A-L3 · test: tests/test_ladder.py
- [x] P18-05 · Wire ladder into ChatEngine (router stops gatekeeping); tier badge + sources + tokens in UI · deps: P18-04 · spec: A-L3 · test: tests/test_chat*.py, tests/test_chat_ui.py
- [x] P18-06 · compare + trip-plan helpers (structured) · deps: P18-04 · spec: A-L5 · test: tests/test_helpers.py
- [x] P18-07 · Live: news/travel/compare questions climb the ladder; ledger shows each tier · live OK: local answer 7s; web answer w/ sources 32s; Claude tier for trip plan; ledger + audit show each tier

## P19 Cards, scheduler, briefing (A-C, A-S)
- [x] P19-01 · `card` table + CardStore (add/list by day/search/star/read) · spec: A-C1 · test: tests/test_cards.py
- [x] P19-02 · Cards API + Today & Archive UI + discuss-in-chat · deps: P19-01 · spec: A-C2 · test: tests/test_cards_api.py, tests/test_cards_ui.py
- [x] P19-03 · DETERMINISTIC scheduler (no LLM in scheduling) + `job` table, catch-up, idempotent per (job,day), every run audited, failure -> card 'brief failed: reason' + retry · spec: A-S1 · test: tests/test_scheduler.py
- [x] P19-04 · Feed fetcher (RSS + search fallback), dedup, freshness filter · spec: A-S4 · test: tests/test_feeds.py
- [x] P19-05 · Greeting + thought of day (no repeat 60d) + weather · deps: P17-01, P19-01 · spec: A-S2 · test: tests/test_brief.py
- [x] P19-06 · morning_brief job: code collects data first, LLM only writes prose; if LLM fails ship plain headlines list; local/politics/business/tech cards · deps: P19-03, P19-04, P19-05 · spec: A-S2 · test: tests/test_brief.py
- [x] P19-07 · ai_research job + skill `ai-news` (arXiv, HF papers, HN, lab blogs) · deps: P19-03, P19-04 · spec: A-S3 · test: tests/test_ai_news.py
- [x] P19-08 · `/brief` + Refresh button · deps: P19-06 · spec: A-S5 · test: tests/test_brief.py
- [x] P19-09 · Live: real feeds -> today's cards; archive shows yesterday · live OK: real feeds -> 5 cards + AI digest 7 cards, weather, greeting; archive lists days

## P20 Desktop shell + autostart (A-D)
- [x] P20-01 · Launcher: start serve+worker(+ollama) hidden, health/restart, single instance, log rotation · spec: A-D3 · test: tests/test_launcher.py
- [x] P20-02 · pywebview window + tray, close-to-tray · deps: P20-01 · spec: A-D1 · test: tests/test_shell.py + manual
- [x] P20-03 · Autostart toggle (Startup shortcut) in Settings · deps: P20-01 · spec: A-D2 · test: tests/test_autostart.py
- [~] P20-04 · Live: logout/login, Today opens with fresh brief · PARTIAL: launcher smoke + real pythonw window + single-instance + tray verified; autostart toggle left OFF for user (Settings > General or `python -m kai autostart on`); reboot test pending user

## P21 Voice (A-V)
- [x] P21-01 · STT faster-whisper (en+bn), /api/voice/stt · spec: A-V1 · test: tests/test_stt.py (fixture wav)
- [x] P21-02 · Mic button + recorder in UI, voice -> ladder · deps: P21-01, P18-05 · spec: A-V1, A-V3 · test: tests/test_voice_ui.py
- [x] P21-03 · TTS (Windows SAPI en/bn first; optional Kokoro; edge-tts only as opt-in cloud fallback; sentence-chunked streaming + barge-in), speak toggle, spoken greeting · spec: A-V2 · test: tests/test_tts.py
- [x] P21-04 · Live: speak a question, hear the answer · live OK: whisper small installed (user-approved), SAPI clip transcribed correctly; physical mic click-test left to user

## P22 Memory + idle brain (A-M, A-B)
- [x] P22-01 · `memory` table + two-phase extractor (extract facts -> ADD/UPDATE/DELETE/NONE vs existing), no fabrication, echo suppression, dated · spec: A-M1 · test: tests/test_memory.py
- [x] P22-02 · Embedding recall top-K in prompts; share-with-Claude toggle · deps: P22-01 · spec: A-M1, A-M3 · test: tests/test_memory.py
- [x] P22-03 · Memory page (view/edit/delete/pin) · deps: P22-01 · spec: A-M1 · test: tests/test_memory_api.py
- [x] P22-04 · Weekly style profile distillation · deps: P22-02 · spec: A-M2 · test: tests/test_style.py
- [x] P22-06 · Unified search facade over cards, memory, chats, tasks (one search box) · deps: P19-01, P22-01 · spec: A-C, A-M · test: tests/test_search_facade.py
- [x] P22-05 · Idle brain loop -> idea cards, rate limits, topic weights · deps: P19-01, P22-02 · spec: A-B1 · test: tests/test_idle.py

## P23 UI redo (A-UI)
- [x] P23-01 · New shell: sidebar + home = greeting + cards + chat dock · deps: P19-02, P16-09 · spec: A-UI1 · test: tests/test_ui*.py + browser check
- [x] P23-02 · Polish: dark/light, shortcuts, mobile width, empty states · deps: P23-01
