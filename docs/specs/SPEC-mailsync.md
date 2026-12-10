# SPEC — Mail incremental sync (MS-*)

Analysis: `docs/analysis/ANALYSIS-mail-incremental-sync-2026-12-02.md`. Tasks: `docs/tasks/TASKS-mailsync.md`.
Defaults (change by editing here): first-sync window **7 days**, retention **90 days**, bodies **not stored**, older mail loaded **on demand**.

## MS-01 Principle
The Mail page and the mail agent tools read a **local store**. Providers (Gmail, IMAP) are only asked for what changed since a stored cursor. Opening Kai after a gap fetches from the last cursor to now; it never starts from nothing unless a cursor is invalid.

## MS-02 Tables (additive migration in `store.py`)
- `mail_sync(account_id pk, kind, cursor, uidvalidity, last_uid, backfill_floor_ts, page_token, phase, last_sync_ts, last_error)`. `phase` is `backfilling|ready|error`. Gmail `cursor` = `historyId`.
- `mail_msg(account_id, msg_id, thread_id, from_name, from_addr, from_domain, to_addr, subject, snippet, date_ts, labels_json, in_inbox, unread, dismissed, list_unsub, auto_submitted, precedence, first_seen_ts, notified_ts, PK(account_id,msg_id))`. Indexes: `(account_id,date_ts desc)`, `(from_addr)`, `(from_domain)`.
- `mail_triage(account_id, msg_id, category, urgency, reason, summary, topics_json, source, content_hash, ts, PK(account_id,msg_id))`. `source` is `rules|llm`.
- `mail_fts` FTS5 over subject, snippet, from_name, from_addr (content table `mail_msg`, kept in sync by triggers).
- Bodies are never stored. Thread view stays a live fetch.
- A `phase`/`status`-style column makes `tests/test_work.py` require classification of `mail_sync`.

## MS-03 Gmail initial sync
1. `users.getProfile` → keep `historyId` **before** listing (nothing missed in between).
2. `messages.list q="newer_than:7d -in:spam -in:trash -in:drafts"`, 500 per page, newest first; save `page_token` after every page.
3. `messages.get format=metadata` (existing `HEADERS` list), ~10 concurrent; date = `internalDate`; `in_inbox` from `INBOX` label.
4. Rows are written per page. `phase=backfilling` until the window ends, then store the `historyId`, set `backfill_floor_ts`, `phase=ready`.
5. Interrupted run resumes from `page_token`. Cancelling leaves rows in place.

## MS-04 Gmail incremental sync
`history.list(startHistoryId, historyTypes=[messageAdded,messageDeleted,labelAdded,labelRemoved])`, paged. Fetch metadata only for new ids; apply label changes to `labels_json`/`in_inbox`/`unread`; delete rows for deleted ids. On HTTP 404 (history expired): windowed resync of the first-sync window with a new `historyId`; stored rows inside the window that the listing no longer returns (deleted, spam or trash) are deleted, but only when the whole listing ran in one go. Messages carrying SPAM, TRASH or DRAFT labels are never stored; one that gains such a label is dropped. Advance the cursor only after rows are written.

## MS-05 IMAP sync
Initial: select INBOX read-only, store `UIDVALIDITY`, `SEARCH SINCE <date>`, fetch headers in chunks of 100 UIDs (date = `INTERNALDATE`), save per chunk, `last_uid` = max seen. Incremental: `UID FETCH last_uid+1:*`; refresh flags (`\Seen`) for the window. If `UIDVALIDITY` differs: delete that account's rows and redo the initial sync. IMAP has no label history, so archive done elsewhere is seen when a UID leaves the INBOX UID list during the flag refresh.

## MS-06 Triage
- On insert: rules (`classify_email`) write `mail_triage(source=rules)` at once.
- Background queue: rows with `source=rules` and not obviously automated go to the local LLM in batches of 12 (tier L, feature `mail_triage`, logged in the usage ledger). Result updates the row to `source=llm` and adds `topics` (1–3 short lowercase tags). Bad JSON leaves the rules result.
- `content_hash` (subject+snippet) changes force re-triage. The in-memory `triage_cache` is removed.

## MS-07 Runner and endpoints
- Runs at startup (catch-up per account), every 5 minutes, and on `POST /api/mail/sync` (optional `account_id`). One account failing never blocks the others; error goes in `last_error`.
- `GET /api/mail/sync-state` → per account `{phase, last_sync_ts, floor_ts, error, queued_triage}`.
- `GET /api/mail/categorized` and `/api/mail/unified` read the local store and accept the MS-09 query. Response adds `sync` (last-synced info). Contract of existing fields is unchanged.
- Actions (`archive`, `delete`, `dismiss`) update the row first, then call the provider; a provider failure does not lose the local state change but is reported.
- The first sync and any backfill over 200 messages register on the work board (step, elapsed, cancel). Normal incremental syncs are silent.

## MS-08 poll_mail
`poll_mail` becomes a consumer: after a sync, publish `mail.arrived` for rows with `notified_ts is null`, then set it. No first-run special-case flag needed: rows present at the end of an initial sync get `notified_ts` set without publishing. `Ideas` mail source reads unread rows from the store.

## MS-09 Filtering and search
One parser (`mailquery.parse`) turns a Gmail-style string into a structured filter plus free text:
`from:`, `to:`, `subject:`, `after:`, `before:`, `newer_than:`, `older_than:`, `is:unread`, `in:inbox`, `category:`, `urgency:`, `topic:`, `account:`, quoted phrases, and bare words.
- Date → indexed `date_ts` range. `period=today|2d|7d` means real calendar days in the user's `tz`.
- Sender → exact on `from_addr`, `@domain` on `from_domain`, otherwise match `from_name`.
- Subject and free text → FTS5 `mail_fts` (prefix matching), ranked by bm25 then date.
- `category`/`urgency`/`topic` → `mail_triage`.
- Paging: `limit` (default 50, max 200) and `before_ts` cursor. The old 25-item cap is gone.
- Same parser serves the UI filter chips, the Ask box and the agent tool `mail_search`.
- Stage 2 (optional, separate task): embeddings of subject+snippet through the digital-brain embedder for "about X" queries.

## MS-10 On-demand older mail
If a query's `after:`/period starts before `backfill_floor_ts`, or the user presses "Load older": fetch one page (50 messages) before the floor from the provider (`before:<floor>` for Gmail, UID range below the lowest stored UID for IMAP), store it, lower the floor, then answer from the store. Repeated until the range is covered. Only the user's own request triggers it.

## MS-11 Retention, privacy, cleanup
- Housekeeping purges rows older than 90 days (setting `mail.retention_days`); `mail_triage` rows go with them; the floor is raised to the purge date.
- `delete_mail_account` and "disconnect" delete that account's `mail_sync`, `mail_msg`, `mail_triage` rows.
- Nothing is sent anywhere new. LLM calls stay local-tier and logged. No bodies at rest.

## MS-12 Migration of old state
Once, idempotently (`mail.sync_import_v1`): `mail.dismissed` keys set `dismissed=1` on matching rows (and are kept as a pending list for rows that arrive later); `automation.mail_seen` keys set `notified_ts`. Old settings are then left in place for one release, unused.
