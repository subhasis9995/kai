# SPEC-mailboxes: many mailboxes, one Needs-you queue

Rationale and plan: `docs/decisions/ADR-023-mailboxes.md`. Tasks: `docs/tasks/TASKS-mailboxes.md`.

## MB-1 Model
- MB-1.1 A **mailbox** is one connected account (Gmail via Google OAuth, or IMAP/SMTP). Its id is the existing account id (`google:{email}` or `imap:{user}`).
- MB-1.2 Per-mailbox prefs live in setting `mail.account_prefs` (dict keyed by id): `label`, `color`, `agent_access` (`off|read|draft|send`), `triage_enabled`. No mail table; mail stays live-fetched.
- MB-1.3 "Active" is replaced by two ideas: **scope** (what the user is viewing) and **default sender** (the From for new mail).

## MB-2 Tools and identity
- MB-2.1 `mail_search` takes optional `account_id`; default is every mailbox with `agent_access >= read`, merged, each result tagged with `account`.
- MB-2.2 `mail_read_thread`, `mail_save_attachment`, `mail_draft`, `mail_send`, `mail_label` take `account_id`. A reply uses the mailbox the thread arrived in; a cross-mailbox send needs an explicit user choice.
- MB-2.3 The review row records the mailbox from the call arguments (`account_fn(args)`); approval compares against it.
- MB-2.4 "Do not reply to myself" checks every own address.
- MB-2.5 Agent text names the mailbox ("saved in Drafts of Work"), never a fixed provider.

## MB-3 Polling and dedupe
- MB-3.1 The mail poller loops over every `triage_enabled` mailbox.
- MB-3.2 Seen, dismissed, event and idea keys include the account: `{account}:{message_id}`, `mail:{account}:{id}`, `mail:{account}:{thread_id}`.
- MB-3.3 A one-time idempotent migration namespaces existing seen/dismissed ids under the current account.

## MB-4 UI
- MB-4.1 Mail page: mailbox rail (All inboxes + one entry per mailbox with dot, label, counts); scope in the URL `?box=`; scope pill in the header.
- MB-4.2 Compose/reply From picker, defaulting to the arrival mailbox.
- MB-4.3 Every message, card and alert carries a mailbox chip.
- MB-4.4 Settings > Mail manages label, color, default sender, agent access, triage, disconnect.
- MB-4.5 Triage brief on the Mail page: needs reply (draft ready), FYI, handled (undo); ask bar scoped to the mailbox. Drafts are the same review rows as everywhere.

## MB-5 One queue
- MB-5.1 `/api/needs-you` is the single actionable queue: reviews, task approvals, browser hand-offs, PDF input, thread asks.
- MB-5.2 The sidebar drops "Inbox & Reviews"; Activity (bottom of Workspace) carries the badge with tabs Needs you / Running / History / Alerts. `/inbox` and `/reviews` redirect to `/activity`.
- MB-5.3 `needs_you` is no longer written as a copy into the `inbox` table; Today strip, dock, chat cards and the badge read the queue.

## As-built notes
- PMB-01: the "vault key mismatch" in the first review was a false positive (`Vault.has/delete` take a `vault:` handle, `put` takes the bare name). The real defects are the IMAP provider resolution and the fixed "saved in Gmail" text.
