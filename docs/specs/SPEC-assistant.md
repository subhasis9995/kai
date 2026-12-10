# SPEC — Personal assistant (A-*) · P16+

Vision: one desktop app that starts with Windows, greets, briefs, answers everything (news, travel, comparisons, planning), learns the user, speaks and listens. Local-first; external LLMs (Claude CLI subscription, optional others) only when needed and always metered.
Extends `SPEC.md` (C-*, M-*, D-*). Decision record: `docs/decisions/ADR-003-personal-assistant.md`.

## Usage ledger (A-U)
- **A-U1** Every LLM call (local Ollama/llama.cpp, Claude CLI, any external) writes one row to `usage`: ts, provider, model, role, in_tokens, out_tokens, cost_usd (if reported), ms, ref (task/chat/card id), estimated flag. Local rows cost 0 but are counted.
- **A-U2** Claude CLI: parse `--output-format json` usage (tokens, cost). If unavailable, estimate chars/4 and set `estimated=1`.
- **A-U3** Budgets in Settings: daily + monthly cap for external tokens. Warn at 80%, hard stop at 100% -> ladder skips the external tier and says so. Existing per-task/monthly task budgets read the ledger.
- **A-U4** UI: always-visible meter (today/month external tokens, local tokens, % of cap) + Usage page (by day, provider, role, feature chat/brief/task/idle).

## Profile (A-P)
- **A-P1** Settings -> Profile: name, city/locality, state, country (default India), timezone, languages (English, Bengali; not Hindi), interests, news topics, briefing time, tone. Stored in `setting`; editable anytime; used in prompts and news queries.
- **A-P2** Reply language follows the user's message (English or Bengali); briefing language is a setting.

## Answer ladder (A-L)
- **A-L1** Every non-command chat turn: LOCAL answer with JSON self-assessment {answer, confidence 0-1, needs_web, needs_expert} -> if low confidence or needs_web: WEB (multi-query DDGS + fetch top pages + extract text) -> local answers from evidence with citations -> if still low, or task class is complex (trip plan, comparison, analysis), or user says "think harder": CLAUDE. The router no longer gatekeeps knowledge questions.
- **A-L2** Time-sensitive words (today, latest, price, score, news, weather, current year) force the web tier.
- **A-L3** Each reply carries tier badge (local | web | claude), sources, tokens used. Never says "I can't" before the ladder is exhausted; if budget blocks Claude it says exactly that and offers retry later.
- **A-L4** Tools are plain Python functions (web_search, fetch_page, weather, compare, plan). ADK `google_search` is Gemini-only and is NOT used with local models.
- **A-L5** Structured helpers: `compare A vs B` -> table card; `plan trip` -> itinerary card; both saved as cards.

## Cards + archive (A-C)
- **A-C1** `card` table: id, day, kind (greeting|news|ai|idea|answer|plan|compare), category, title, body_md, sources_json, tier, tokens, starred, read, created_at. Day-wise archive queryable by date/kind/text.
- **A-C2** UI: Today (grouped, unread first), Archive (date list + search), star, dismiss, "discuss" opens chat seeded with the card.
- **A-C3** Chat answers can be pinned to a card.

## Scheduler + briefing (A-S)
- **A-S1** Scheduler in the worker: persisted `job` table (name, time, last_run, status); catch-up on start (PC off at 7am -> run at login); idempotent per (job, day).
- **A-S2** `morning_brief`: greeting (name, day/date, weather for city) + thought of the day (generated, no repeat within 60 days) + cards: Local (city), India politics, India business, Tech. Sources = RSS (The Hindu, Indian Express, Economic Times, Mint, TOI, Inc42, city feeds) + search fallback. Local model summarizes; Claude only for final "top 5 today" if budget allows.
- **A-S3** `ai_research`: arXiv (cs.AI/CL/LG), Hugging Face daily papers, Hacker News, lab blogs -> dedup by URL -> ranked cards. Exposed as skill `ai-news`.
- **A-S4** News quality: dedup by url + title similarity, drop >36h old, always show source + time; never invent items (summarize fetched text only).
- **A-S5** Manual: "Refresh now" button and `/brief`.

## Idle brain (A-B)
- **A-B1** When no chat/task activity for N minutes (setting) within active hours, propose `idea` cards (interest follow-ups, unfinished tasks, reading, reminders from memory). Max K/day, none during budget stop, dismissals lower that topic's weight.

## Memory (A-M)
- **A-M1** `memory` table: fact, kind (preference|fact|habit|goal), source msg, confidence, last_used, pinned. After each chat the local model extracts candidates; dedup; user can view/edit/delete/pin. Top-K relevant (nomic-embed-text) injected per prompt.
- **A-M2** Style profile: weekly distilled editable paragraph (tone, verbosity, topics, decision style) in system prompt.
- **A-M3** Privacy: local only; sent to external providers only when relevant to that call and toggle "share memory with Claude" is on.

## Voice (A-V)
- **A-V1** STT: `faster-whisper` on CPU (multilingual small: English + Bengali); browser MediaRecorder -> `/api/voice/stt`; push-to-talk, optional hands-free.
- **A-V2** TTS: Windows SAPI/WinRT voices (en-IN, bn-IN if installed), optional Kokoro (Piper is archived); edge-tts only as opt-in cloud fallback; toggle "speak replies"; greeting can be spoken.
- **A-V3** Voice goes through the same ladder; reply shown and spoken.

## Desktop shell (A-D)
- **A-D1** `pywebview` (Edge WebView2) window on the existing web UI; tray icon (open, brief now, mute, quit); single instance; close-to-tray.
- **A-D2** Autostart at Windows login (Startup shortcut, toggle in Settings). Launcher starts serve + worker (+ Ollama if down) hidden, then window; Today view first open of day.
- **A-D3** Launcher restarts dead worker/server; log rotation in `data/`.

## UI (A-UI)
- **A-UI1** Sidebar: Today, Archive, Chat, Tasks, Skills, Memory, Usage, Settings. Home = greeting + today's cards + chat dock. Dark/light, shortcuts, mobile-width safe.

## Cross-cutting: audit, logging, errors, gateway (A-X) — apply to ALL code from P16 on
- **A-X1** Logging: one structured JSON logger (`kai.log`), rotating files in `data/logs/` (app, worker, scheduler), levels used properly, correlation id per request/job/task/card. Secrets, tokens, API keys, email/phone and message bodies are redacted at INFO; full text only at DEBUG (off by default).
- **A-X2** Errors: `AppError(code, message, hint, retryable)` hierarchy with stable codes (PROVIDER_DOWN, TIMEOUT, BAD_OUTPUT, BUDGET_STOP, NO_SOURCES, VALIDATION, NOT_FOUND, CONFLICT, INTERNAL). Expected/domain errors are returned as structured results (the model and UI can correct/explain). Unexpected faults are logged with traceback and shown as an opaque INTERNAL error + correlation id. No bare `except Exception: pass`; no silent empty returns. API returns `{error:{code,message,hint}}`; UI shows a readable toast and degraded-mode result.
- **A-X3** Audit: append-only `audit` table: ts, actor (user|scheduler|system), action, target, outcome (ok|fail|denied|skipped), error_code, latency_ms, meta (names/sizes/counts only, never argument values or message text). Covers: every LLM call, every web fetch, every scheduled run, every card/memory/profile/setting write, every approval, every budget stop, every autostart change. Audit write failure is logged and swallowed; it must never fail the action. Read-only API + viewer with filters; retention setting (default 180 days).
- **A-X4** Sweep: existing `except Exception` sites are converted to typed handling with log + audit (P16-04).
- **A-X5** Single LLM gateway: every model call (local, Claude, external) goes through `ask(role, prompt, ref)`: per-role provider routing, timeout, bounded retry with backoff, circuit breaker per provider (fail fast, half-open probe), optional LRU cache for deterministic prompts, emits log + audit + usage ledger row. Nothing else may call a provider directly.
- **A-X6** Health: `/api/health` and Diagnostics page: provider status, breaker state, scheduler last/next run, last 20 errors, disk/log size.
- **A-X7** Destructive actions (delete memory/cards/skills, clear archive, autostart off, external send) need explicit confirmation as a separate step; the tool refuses the first call.
- **A-X8** Determinism: schedulers, reminders, budget checks, dedup and routing of already-known commands never depend on an LLM. LLM is never the source of truth; structured tables are. A failed LLM step degrades to plain data (e.g. headlines list), never to nothing.
- **A-X9** Prompts live in `prompts/*.md` (versioned, one file per prompt, includes date/profile placeholders), loaded through one loader, with golden-fixture tests. No prompt strings scattered in code.
- **A-X10** Pluggable delivery sinks (in-app card, tray toast, optional Telegram/email/voice) behind one `notify()` interface.

## Resource management (A-R) — added after live use
- **A-R1** Single-resident models (default ON, 6 GB GPU): before a local model is used, every other model on either engine (Ollama, llama-server) is unloaded first; the embeddings model is protected. Idle models are unloaded after `models.idle_minutes` (10); changing a role frees models no role uses; Ollama keep-alive is 10 min.
- **A-R2** One shared DB connection is serialised by a lock (`LockedConn`); `with conn:` is one atomic transaction. No cursor is shared across threads.
- **A-R3** Every long-lived thread (janitor, scheduler, idle brain, memory learner) wakes and exits on `svc.stop`; short tasks use bounded executors that are shut down; jobs run in their own threads so a slow one never blocks another; CPU-heavy work (speech-to-text) never runs on the event loop.
- **A-R4** Janitor (every 60 s): free idle models, unload idle speech model, audit retention (daily), gc.
- **A-R5** Graceful shutdown (`/api/system/shutdown`, also on Ctrl+C): stop loops, join threads, stop learner, unload all models, release RAM. The desktop shell calls it before killing children. `/api/health` shows RSS, thread names and resident models.
- **A-R6** HTTP/file handles are released after use (search sessions, child log files, per-call clients).
