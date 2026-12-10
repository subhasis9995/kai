# ADR-023: many mailboxes and one Needs-you queue

Status: proposed (plan approved 2026-12-02). Spec: `docs/specs/SPEC-mailboxes.md`.

## Context
- Accounts, routes and UI already handle several mailboxes, but agent tools, pollers, dedupe keys and "me" follow one active account.
- Approvals and hand-offs show in Inbox, Activity, the dock, Today and chat cards with no single queue; `needs_you` rows in the `inbox` table are copies.
- ADR-025 / E-INB1 say Inbox is the approval queue; the code put actionable approvals in Activity.

## Decisions
1. Keep live fetch (no mail table). Per-mailbox prefs in one setting.
2. Every mail tool carries an account; reads fan out across mailboxes by default, writes never cross mailboxes silently.
3. All dedupe/seen keys include the account.
4. One actionable queue (`/api/needs-you`) behind Activity; Inbox leaves the top nav; the alert feed becomes an Activity tab.
5. Mail page becomes an agent-first triage brief, not a list.

## Consequences
- ADR-025 and E-INB1 updated in PMB-10.
- Sidebar edits build on the uncommitted Threads change.
