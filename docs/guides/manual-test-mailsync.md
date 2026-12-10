# Manual test: incremental mail sync (PMS-13)

Needs a real Gmail account and, if you use one, an IMAP mailbox. Costs nothing (triage runs on the local model).

1. **First sync.** Start Kai, open `/mail`. The mailbox shows "Syncing…" and, on a big inbox, a job on the work board (Cancel works; run again and it resumes). Mail from the last 7 days appears; the label becomes "Synced HH:MM".
2. **Reopen is incremental.** Quit and restart Kai, open `/mail`. The page shows at once from the local store. In the log (`mail sync`) the mode is `incremental`, and no inbox listing call is made.
3. **New mail.** Send yourself a mail. Within five minutes (or press Refresh) it appears and one notification arrives; old mail does not notify.
4. **Actions stick.** Dismiss one, archive one, restart Kai: both stay gone. The archived one is also archived in Gmail.
5. **Filters.** In the box type `from:alice after:2026-11-01`, `subject:"q4 plan"`, `is:unread category:needs_reply`, `topic:invoice`. Results come from the store (instant, works offline).
6. **Older mail.** Press "Load older mail": about 30 days more loads. Repeat until it stops ("Reached the retention limit." at `mail.retention_days`, default 90).
7. **Agent.** In chat ask "what mail did I get from Alice last week?" - the answer uses `mail_search` on the store.
8. **Expiry.** Leave Kai closed for more than a week, reopen: one windowed resync, no duplicates, no re-notification.
9. **Remove a mailbox** in the UI: its stored mail disappears; adding it again does a fresh first sync.

Record any failure in `docs/tasks/PROGRESS.md` and re-open PMS-13.
