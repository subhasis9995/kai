# ADR-022 - Threads: one object for notes and goals, held by Kai (2026-12-01, final)

Supersedes the earlier draft `ADR-022-mandates-and-signals` (removed; its content is folded in here).
Evidence: `docs/analysis/ANALYSIS-goal-note-flow-2026-12-01.md` (product review and research), `docs/analysis/ANALYSIS-threads-impact-2026-12-01.md` (impact).

## Context
Goals are a dated checklist and notes are a filing cabinet; Kai only reads them. In chat they are separate paths (`/goal`, `/plan`, `/note`, tools
`note_add`, `goal_create`, ...). An AI co-worker should instead capture anything, understand it, keep it alive, act on it between visits, and let the
user see and audit what happened.

## Decision
1. **One object, the Thread.** "Note" and "Goal" stop being objects; they are stages of a thread. UI word: **Threads**. Internal facets keep the old tables.
2. **Chat has one door: `/thread`.** `/note`, `/goal`, `/plan`, `/notes`, `/goals` and natural phrases ("take a note", "remember", "I want to", "my goal is",
   "track this") all create or open a thread through one capability family `thread_*`. The old tool names (`note_add`, `goal_create`, ...) are replaced, not aliased: there is nothing to stay compatible with (see decision 11).
3. **Maturity, not type.** `captured` -> `shaped` -> `pursued`; state `open | parked | resolved` (resolution `done | kept | dropped`); health derived
   (`moving | needs_you | blocked | drifting`). No one chooses a type at capture. Promotion to *pursued* is one tap or an accepted proposal.
4. **A pursued thread holds a mandate** (what a goal becomes): outcome and why, `done_when` criteria (`evidence` or `user`), living plan steps (owner
   `kai | user | either`), asks (questions only the user can answer), autonomy 0-4 (default 2), budget, never-rules, heartbeat. Dates are optional
   (`due` only for external deadlines); progress is "criteria 2 of 3", not a percent.
5. **One timeline per thread** (`thread_entry`): captures, Kai's read, moves, asks, answers, results, links, state changes. It is **append-only and
   hash-chained** (chain over a content hash so a user-requested erase leaves a tombstone and a valid chain). It is the thread's audit trail; every
   mutating action also writes a metadata-only row to the global `audit` table (A-X3 rules) and tags usage-ledger rows with the thread.
6. **Multi-threaded conversation.** A thread can have many conversations (`thread_conversation`: owner chat, later chats, routine/heartbeat runs); a chat can
   hold many threads (a primary focus and secondary ones, switchable by words like "back to the Rust thread"). Threads may have a `parent_id` (a plan step can be
   promoted to a child thread). Every chat turn that touches a thread records `thread_refs`, and each entry links back to its chat message.
7. **Persistence and tracking.** Everything lives in SQLite (restart-safe, offers and pending asks included), has a short human ref (`T-12`), shows on the
   work board when a run is live, in Activity, search and Today, with `rev` optimistic concurrency (user edits win, Kai re-plans).
8. **Signals are triaged by Kai** (L tier): intent, entities, links, summary, with confidence tiers (>= 0.8 act and show a receipt with undo, 0.5-0.8 one chip,
   < 0.5 leave captured). A capture that matches an existing thread is appended to it, never duplicated. Repeated unlinked captures propose a pursuit; Kai never
   creates a mandate without a yes.
9. **Heartbeat (Kai works between visits)** only for pursued threads: wake on cadence, new linked signal, drift or finished run; L-tier gate first, H1 plan only
   when worth it, tools limited by autonomy through the ToolRegistry and policy engine, weekly budget from the usage ledger, no-op back-off, cancel on the work board.
   A thread can never raise its own autonomy; `done` needs the user's confirmation below autonomy 4.
10. **Optional backup, off by default, `private` threads never exported:** local Markdown vault (default), Google Drive one-way with `drive.file`, Google Tasks for
    dated user-owned steps (already two-way). Google Keep is not possible on personal accounts (Workspace-only API).
11. **Start fresh, no compatibility layer.** Verified on 2026-12-02: the real database holds 0 notes, 0 goals, 0 milestones, 0 goal links and 0 to-dos, so there is
    nothing to migrate and nothing to keep in step. No dual-write, no migration, no deprecated tool aliases, no old API views, no feature flag, no redirects to maintain.
    The `note` and `goal` tables stay only as **facets** owned by ThreadStore (the note body with its Google Tasks and job links; the mandate with its plan and tracker),
    because they hold working logic that is not worth rewriting. Old user-facing surfaces (tools, cards, pages, API routes, tests) are replaced task by task, in the same
    change that adds their thread replacement. `/note`, `/goal`, `/plan` stay only as typing habits: routing words that open the thread flow, not deprecated aliases.
    Rollback is git, not a flag.

## Alternatives rejected
- Keep Goals and Notes and add a bridge: two vocabularies in chat, two UIs, the same orphan-note problem.
- A new generic feed (ChatGPT Pulse style): OpenAI is folding it into user-owned scheduled tasks; no owner, no stopping rule.
- A physical single table now (no `note`/`goal` tables): the data is empty so migration risk is nil, but the Google Tasks sync, job links, goal tracker and planner would all be rewritten for no user-visible gain; facets keep that logic.
- Dual-write and a staged retirement of the old objects: only worth it with data to protect; the database is empty.
- Routines and watches folded in now: out of scope, linked instead.
- Names Intent, Seed, Loop: collide with routing intent, chat seeding and the agent loop in the code.

## Consequences
- Large cross-cutting change (chat, brain catalog, context, UI, Google, tests); mitigated by small tasks that each replace one old surface, golden routing rows and the baseline in PTR-01. Old tests for a replaced surface are rewritten in that same task.
- New guards required before merge: `tests/test_work.py` classification of new status tables, `tests/test_one_door.py` for the heartbeat caller,
  `tests/test_catalog_coverage.py` for new tools, golden routing rows (en + bn).
- The prompt must not grow: a single capped `threads` context section replaces `goals` and `notes`.
- Risk of noisy wakes and wrong links is handled by autonomy default 2, budgets, back-off, receipts with undo and correction feedback to the digital brain.
