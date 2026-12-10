# TASKS — Mail incremental sync track (PMS-series)

Same protocol as `CLAUDE.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; strict TDD; log to `PROGRESS.md`; update `NEXT`).
Specs: `docs/specs/SPEC-mailsync.md` (MS-*). Analysis: `docs/analysis/ANALYSIS-mail-incremental-sync-2026-12-02.md`.

## Definition of Done for EVERY task here
- Failing test first, then code, then green, then `[x]` here, then a `PROGRESS.md` line, then `NEXT`.
- Blocking provider/DB work goes through `aio.run_blocking` / `xcall` like today; nothing blocks the event loop.
- Every LLM call stays on the gateway (`BrainLLM`, tier L, feature `mail_triage`). A new caller is classified in `tests/test_one_door.py`; a new table with a `status`/`phase` column in `tests/test_work.py`.
- Zero new ruff findings; existing mail tests (`tests/test_google*.py`, `Mail.test.tsx`) stay green.

## Phase S0 — Storage
- [x] PMS-01 · (MS-02) Tables `mail_sync`, `mail_msg`, `mail_triage`, FTS5 `mail_fts` + triggers, as additive migration in `src/backend/kai/store.py`; store class `src/backend/kai/google/mailstore.py` (upsert, get, mark state, purge, delete_account). Schema lives in `MailStore` (like `NotesStore`); `mail_sync` uses `phase` (no `status` column), so no `tests/test_work.py` entry is needed. Tests `tests/test_mailstore.py`: create, upsert idempotent, migration twice, FTS stays in sync on update/delete.

## Phase S1 — Providers
- [x] PMS-02 · (MS-03, MS-04) Gmail sync in `src/backend/kai/google/mailsync.py`: `initial` (historyId first, paged, resumable) and `incremental` (history.list, 404 fallback), plus `GmailProvider.history_since` / `list_page`. Extend `google/fakeserver.py` with history and pagination. Tests `tests/test_mailsync_gmail.py`: resume after crash, new mail arrives mid-initial, label change, delete, expired history. Deps: PMS-01.
- [x] PMS-03 · (MS-05) IMAP sync: `ImapSmtpProvider.fetch_since_uid`, `search_since`, flag refresh; UIDVALIDITY reset. Tests `tests/test_mailsync_imap.py` with the fake IMAP factory. Deps: PMS-01.

## Phase S2 — Triage and query
- [x] PMS-04 · (MS-06) Persisted triage queue: rules on insert, batched local LLM writing `mail_triage` with `topics`; remove `triage_cache` from `build_google`. Tests `tests/test_mailtriage.py`: restart keeps results, bad JSON keeps rules, hash change re-triages, ledger row written. Deps: PMS-01.
- [x] PMS-05 · (MS-09) `src/backend/kai/google/mailquery.py`: parser + SQL/FTS builder; paging. Tests `tests/test_mailquery.py` for each operator, quoting, tz-correct "today", domain match, topic, empty query. Deps: PMS-01, PMS-04.

## Phase S3 — Runner, API, consumers
- [x] PMS-06 · (MS-07) Sync runner: startup catch-up, 5-min timer in `automation/service.py` loop list, `POST /api/mail/sync`, `GET /api/mail/sync-state`; `/api/mail/categorized` and `/unified` read the store through `mailquery`; actions update rows first; work-board job for first sync / big backfill (cancel works, state resumes). Tests `tests/test_mail_api_store.py`, `tests/test_work.py`. As built: the page uses the store only when `q` is empty (period browsing); a text query still searches the provider live until PMS-08/09 add the grammar and the older-than-floor fallback; providers without sync calls (test doubles) keep the old live path. Deps: PMS-02, PMS-03, PMS-04, PMS-05.
- [x] PMS-07 · (MS-08) `poll_mail` and `Ideas` mail source consume the store; `notified_ts`; no event for rows that existed at the end of an initial sync. Tests `tests/test_poll_mail_store.py`. Deps: PMS-06.
- [x] PMS-08 · (MS-09) Agent tool `mail_search` accepts the same query grammar and reads the store first (live provider only when the range is older than the floor); update catalog card + golden rows (`tests/golden/routing*.jsonl`); `tests/test_catalog_coverage.py` green. Deps: PMS-05, PMS-06.

## Phase S4 — Older mail, retention, migration
- [x] PMS-09 · (MS-10) On-demand backfill page (`before` floor / UID range), lowers `backfill_floor_ts`; triggered by "Load older" and by a query older than the floor. Tests `tests/test_mail_backfill.py`. Deps: PMS-06.
- [x] PMS-10 · (MS-11, MS-12) Retention purge in housekeeping (`mail.retention_days`, default 90), account-delete cleanup in `delete_mail_account`, one-time import of `mail.dismissed` / `automation.mail_seen` (`google/prefs.py`). Tests `tests/test_mail_retention.py`, `tests/test_mail_import.py`. Deps: PMS-06.

## Phase S5 — UI
- [x] PMS-11 · Mail page: last-synced label + Refresh, filter chips (date, sender, category, topic, unread) and a query box using the MS-09 grammar, "Load older", sync progress for the first sync, real "today". Files `src/ui/src/routes/Mail.tsx`, `src/ui/src/api/googleHooks.ts`, `src/ui/src/routes/Mail.test.tsx`; tsc + eslint clean. Deps: PMS-06, PMS-09.

## Phase S6 — Optional and acceptance
- [x] PMS-12 · (MS-09 stage 2, optional) Embeddings of subject+snippet via the digital-brain embedder for "about X" search. Deps: PMS-05.
- [!] PMS-13 · Live acceptance `[USER]`: real Gmail and IMAP accounts — first sync, close/reopen Kai after a gap and confirm only new mail is fetched (check logs/API call counts), archive in Gmail web and see it leave, filters by date/sender/subject/topic, Load older. Guide `docs/guides/manual-test-mailsync.md`. Deps: all above.
