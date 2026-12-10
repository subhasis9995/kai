# Manual Test Guide: Multiple Mailboxes & Needs-You Queue (PMB-01..10)

## Prerequisites
1. Start the backend and UI (`uv run python -m kai` and `npm --prefix ui run dev` or the built app).
2. Connect at least two mailboxes (e.g. Gmail as **Work** and an IMAP/second Gmail as **Personal**).

## 1. Settings > Mail
1. Open **Settings > Mail** (`/settings/mail`).
2. Set **Label** (`Work` / `Personal`), **Color**, **Default sender** star, **Agent access** (`off | read | draft | send`), and **Triage on arrival** toggle.
3. Verify settings persist across page reload.

## 2. Mail Page: Rail, Scope & Triage Brief
1. Open **Mail** (`/mail`).
2. Verify **All inboxes** is selected by default and the header shows `Viewing: All inboxes` plus the triage summary (`Since yesterday: X need you, Y FYI, Z handled`).
3. Click **Work** in the mailbox rail; verify the URL updates to `?box=google:...`, the scope pill updates to `Viewing: Work`, and only Work messages show.
4. Type a query in **Ask your mail…** and submit; verify cited matches are scoped to the selected mailbox and carry mailbox chips.
5. Click **Reply (AI)** on a message; verify the **From Mailbox** picker defaults to the mailbox the thread arrived in, and switching it to another mailbox shows the cross-mailbox warning.

## 3. Chat Hints & Cards
1. In **Chat**, run `/mail work: unread` and `/mail @personal dinner`.
2. Verify mail cards display the mailbox label chip and scope to the requested mailbox.

## 4. One Needs-You Queue (Activity)
1. Trigger a mail send (creates a pending review) and/or a thread ask.
2. Verify **Activity** sits at the bottom of the **Workspace** sidebar group with the Needs-you count badge, and **Inbox & Reviews** is no longer in the top nav.
3. Navigate to `/inbox` or `/reviews` and verify both redirect to `/activity`.
4. Open **Activity > Needs you**; verify the pending review appears once with its mailbox chip. Approve it and verify it clears from Activity, the sidebar badge, and Today.
5. Check **Activity > Running**, **History** (Receipts/Tasks/Browser), and **Alerts** (routine/watch/system notices).
