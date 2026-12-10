# TASKS-mailboxes (PMB-01+)

Specs: `docs/specs/SPEC-mailboxes.md` (MB-*). Decision: `docs/decisions/ADR-023-mailboxes.md`.
Marks: `[ ]` todo, `[~]` in progress, `[x]` done.

- [x] PMB-01 Fix real single-account defects, tests first: IMAP provider resolves the active account (not the last-added legacy one); draft text names the mailbox; `/api/google/accounts/active` accepts `google:` ids.
- [x] PMB-02 `mail.account_prefs`; namespaced seen/dismissed/dedupe keys; idempotent migration. (MB-1.2, MB-3.2, MB-3.3)
- [x] PMB-03 Tools take `account_id`; `account_fn(args)`; `mail_search` fans out; own-address check. (MB-2)
- [x] PMB-04 Multi-account poller and Ideas; `/api/mail/unified`; routes honour `account_id`. (MB-3.1)
- [x] PMB-05 Brain/catalog mailbox hints, chat cards, golden rows.
- [x] PMB-06 Mail UI: rail, scope pill, From picker, Settings > Mail. (MB-4.1..4.4)
- [x] PMB-07 Triage brief and ask bar. (MB-4.5)
- [x] PMB-08 `/api/needs-you` unified queue incl. thread asks. (MB-5.1)
- [x] PMB-09 Activity tabs, nav change, `/inbox` redirect, stop writing `needs_you` to inbox. (MB-5.2, MB-5.3)
- [x] PMB-10 Update ADR-025 / E-INB1, manual test guide.
