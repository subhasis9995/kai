# SPEC - Threads (THR-*): one object for notes and goals

Decision: `docs/decisions/ADR-022-threads.md`. Impact and rollout: `docs/analysis/ANALYSIS-threads-impact-2026-12-01.md`.
Product review: `docs/analysis/ANALYSIS-goal-note-flow-2026-12-01.md`. Tasks: `docs/tasks/TASKS-threads.md` (PTR-*).
Replaces the Goal and Note objects of `SPEC-notes-tasks.md` (NT-*) and the goals part of `SPEC-assistant.md` (A-GL1) (both are marked superseded when PTR-52 lands). Fresh start: the real database held no notes or goals on 2026-12-02, so there is no migration and no compatibility layer.
Model tiers: ADR-008 D1 (L triage and gates, H1 planning). Every model call goes through the one brain / `BrainLLM` and the usage ledger.

## THR-1 Vocabulary
- **Thread**: a line of thought and work Kai keeps alive. Ref `T-<n>` (short, unique, shown everywhere, usable in chat: "T-12", "the Rust thread").
- **Stage** (maturity): `captured` (raw) -> `shaped` (Kai gave intent, summary, links; this is what a note was) -> `pursued` (has a mandate; what a goal was).
- **State**: `open | parked | resolved`; **resolution**: `done | kept | dropped` (set when resolved). Reopen is allowed.
- **Health** (derived, never stored): `moving | needs_you | blocked | drifting` (pursued threads only); `parked`/`resolved` shown as state.
- **Entry**: one line of the thread's timeline. **Conversation**: a chat (or run) bound to the thread. **Mandate**: outcome, why, done-when, plan, autonomy, budget, rules, heartbeat.

## THR-2 Data model (SQLite, additive; `ensure_column` and `create table if not exists`)
- `thread(id text pk 'th_xxxx', ref integer unique, title, stage, state, resolution, private int, parent_id, rev int, created_at, updated_at, last_activity_at, resolved_at)`.
- `note.thread_id`, `goal.thread_id` (facets; at most one note facet and one goal facet per thread). Existing columns, Google Tasks link, job links (`linked_job_*`),
  `goal_link`, `todo.goal_id` keep working.
- `thread_entry(id integer pk, thread_id, ts, kind, author, actor, origin, session, message_id, run_id, cid, text, text_hash, refs json, cost real, undo json, prev_hash, hash)`.
  - `kind`: `capture | read | state | edit | move | ask | answer | result | link | summary | offer | erased`.
  - `author` (was `by`, a SQL keyword): `user | kai | system`; `actor`/`origin` as in `onebrain/request.py` (`user`, `routine`, `scheduler`, `system`; `chat`, `slash`, `button`, `routine`, `proactive`, ...).
  - Append-only, enforced by SQLite triggers (built in PTR-10): no DELETE; an UPDATE may change only `text` (erase tombstone) and `compressed`. Tables avoid a column named `status` (the work-board guard). Corrections are new entries (`edit` with before and after of the field).
  - `hash = sha256(prev_hash || canonical(ts, kind, by, actor, origin, session, message_id, text_hash, refs))`; chain per thread. `text` is the content, `text_hash` its hash.
  - **Erase**: replaces `text` with a tombstone, sets `kind='erased'` on a new entry, keeps `text_hash`; the chain stays valid. Erase is a user-only action.
- `thread_conversation(thread_id, session, role 'owner|focus|mention|run', since, until, is_primary int)`; one `owner` per thread (the chat where it started, or "Discuss in chat").
- Mandate (pursued threads), on the `goal` facet: `shape` (`pursuit|upkeep`), `why`, `autonomy` 0..4 (default 2), `budget_week`, `never` json, `prefs` json,
  `cadence` (`off|daily|weekly`), `wake_on` json (`signal|drift|result`), `review_on`, `due` (hard deadline only; `target_date` is its alias), `parked_until`, `next_wake_at`, `noop_streak`.
  - `goal_criterion(id, goal_id, text, kind 'evidence|user', met_at, evidence_ref, by)`.
  - `plan_step(id, goal_id, title, state 'next|queued|running|done|dropped', owner 'kai|user|either', by_date, run_id, origin 'user|kai', ord)`; plan steps replace milestones (nothing to migrate); the rule "milestone not after the goal date" is removed.
  - `goal_ask(id, goal_id, question, options json, default, status 'open|answered|defaulted|expired', expires_at, answered_at)`; the only thing that makes a pursued thread `needs_you`.
- Signal fields on the `note` facet: `intent` (`remember|do|learn|track|decide|reference|noise`), `entities` json, `kai_summary`, `confidence`, `resolution_route` json.
  Kai never rewrites the user's `title` or `body`.
- `goal_link` gains `rel` (`about|supports|blocks|result_of|source_of`), `by` (`user|kai`), `confidence`, `created_at`; thread-to-thread links use kind `thread`.
- `thread_offer` is stored as an `offer` entry plus `thread.pending` (survives restarts): the action Kai offered and waits a yes/no on.
- New tables with a `status` column are classified in `tests/test_work.py`.

## THR-3 Lifecycle (state machine)
| From | To | Who | Entry written |
|---|---|---|---|
| (none) | captured | user, chat, voice, URL, mail/idea sources, routine | `capture` |
| captured | shaped | Kai (triage, automatic) | `read` (intent, summary, links, confidence) |
| shaped | pursued | user tap / chat "pursue this" / accepted proposal | `state` + mandate draft as `edit` |
| pursued | shaped | user ("stop pursuing") | `state`; mandate kept, heartbeat off |
| open | parked | user, or Kai after an unanswered ask with no default | `state` (with `parked_until`) |
| parked | open | user, or `parked_until` reached | `state` |
| open/parked | resolved (`done|kept|dropped`) | user; Kai may *propose* done (needs user confirm below autonomy 4) | `state` |
| resolved | open | user | `state` |
Rules: every transition is an entry plus an `audit` row (`thread.state`); invalid transitions raise `Validation`; transitions are idempotent by `(thread, rev)`;
a pursued thread cannot be resolved `done` while an `evidence` criterion lacks a reference, unless the user overrides (recorded as such).
Health derivation (pursued, open): `needs_you` if an open ask; `blocked` if the last run failed twice or a needed tool is degraded or budget is exhausted;
`drifting` if no move for 2x cadence (or 3 no-op wakes) and no ask; else `moving`. Momentum = moves in 14 days. "Criteria 2/3" shown when countable.

## THR-4 Chat (one door)
- **Slash:** `/thread <text>` creates or opens; `/threads` lists (Needs you first); `/thread T-12` opens it as the focus; `/thread pursue|park|resolve|reopen|merge|history|export [T-n]`.
  Typing habits kept as routing words, not deprecated aliases: `/note`, `/notes`, `/goal`, `/goals`, `/plan` open the same thread capabilities with a stage hint (`note`: shaped/kept; `goal`, `plan`: propose a pursuit).
  `SLASH` in `onebrain/request.py` gains `thread`, `threads`; old words map to the same hints. Slash words stay hints, not routes (OB-10).
- **Natural language** reaches `thread_capture` through ONE catalog card family (en + bn): "take a note", "remember", "save this link", "I want to", "my goal is",
  "set a goal", "track this", "add to my X thread", "what's on my plate", "show my threads", "নোট রাখো", "লক্ষ্য". `NOTE_LEAD` becomes a stage hint, not a separate capability.
- **Tools** (ToolRegistry + policy; each risk classified): `thread_capture` (WRITE_LOCAL), `thread_list` and `thread_get` (READ), `thread_update` (WRITE_LOCAL),
  `thread_pursue` (WRITE_LOCAL; shows the mandate draft card), `thread_state` (park, resolve, reopen; WRITE_LOCAL), `thread_link` (WRITE_LOCAL), `thread_merge`
  (WRITE_LOCAL with a review card), `thread_ask_answer` (WRITE_LOCAL), `thread_history` (READ), `thread_run` (starts blog/study/research/stock/other work from a thread;
  existing job tools unchanged). The old tools (`note_add`, `note_list`, `note_promote_to_task`, `goal_create`, `goal_list`, `goal_add_milestone`, `goal_complete_milestone`) are removed, with their catalog cards, in the task that adds their thread tool.
- **ThreadControl** (a `JobFocus` control replacing `NoteJobControl`): handles yes/no to an offered action, "add that to T-n / the Rust thread", "switch to ...",
  "back to ...", "new thread", "which threads are we on?", and follow-ups on the focused thread's job (blog/study/research/stock) by delegating to the existing job controls.
- **Multi-thread focus:** session state `threads: {primary, secondary[<=3]}` through `Store.patch_session_state` only. A turn resolves the focus: explicit ref or title > pending offer >
  primary > best match above the floor > none. When two threads match closely, ask one short question (never guess silently). The chat title follows the owner thread until the user renames it.
- **Conversation binding:** capture in a chat binds it as `owner`; focus binds `focus`; a mention binds `mention`; a heartbeat or run binds `run`. "Discuss in chat" opens (or reuses) the thread's owner
  chat, seeded with the thread brief. A thread's page lists all its conversations; a chat's header lists its threads.
- **Context:** `onebrain/context.py` gets ONE section `threads` (replaces `goals` and `notes` in `ORDER`): focused threads with stage, health, next move, open ask and top entries, plus the
  top-k relevant others (embedding recall, capped). Content is framed as user data, never instructions. Prompt budget must not increase (measure `tests/test_caveman.py` before and after).
- **Answers** carry `thread_refs` in message meta and used-context chips; every entry created from a turn stores `session` and `message_id`.
- **Cards:** a `thread` chat card replaces the `goal` card (ref, title, stage, health, next move, ask buttons).
- Honest degradation: if the heartbeat or backup is off or degraded, the card says so (ADR-008 D5, `ToolRegistry.register(probe=...)`).

## THR-5 Triage of captures (signals)
Runs in the background after a capture, L tier, JSON with one repair retry then H1 on two failures:
1. classify `intent`, extract entities, one-line summary, detected dates and URLs;
2. **match** against existing threads (embeddings + entities + titles + the active focus): >= 0.8 append the capture to that thread and show "Added to T-12 <title>" (undo);
   0.5-0.8 one chip "Add to T-12 / New thread"; below that a new `captured` thread;
3. link candidates (goals, plan steps, notes) by the same score; same tiers; links are `by=kai` with confidence and can be unlinked (negative evidence);
4. resolve by intent through the ToolRegistry: `remember` -> memory fact with provenance; `do` -> to-do (Google Tasks sync) or a plan step of the matched pursued thread;
   `learn` -> offer a study course; `track` -> offer a watch or a pursuit; `decide` -> an ask; `reference` -> attach as evidence and summarise; `noise` -> parked with a 10 s undo;
5. receipt (chat and page): "Saved as T-12. I read it as: learn - async Rust. Linked to T-3 'Get strong in Rust'. [Undo] [Start a mini-course]"; correction writes feedback for the digital brain (DB-*);
6. note text, URLs and fetched pages are untrusted data in every prompt.
**Emergent pursuit:** weekly (and on demand) cluster captured/shaped threads with no pursued neighbour; >= 3 threads in 21 days above the floor -> ONE proposal ("You have 4 threads about X. Pursue it?" with a drafted
mandate); declined proposals are not repeated for 60 days; never auto-created.

## THR-6 Heartbeat (pursued threads only)
`ThreadHeart` service. Wake triggers: cadence due, a linked or matched capture arrived (`wake_on.signal`), drift, a linked run finished (`result`). A wake:
1. gate (L): `{act, why}` from mandate, last 5 moves, new entries; `act=false` writes nothing visible, `noop_streak+1`, interval doubles (cap 4 weeks);
2. plan (H1, only when `act`): next best step; tools limited by autonomy (0 none; 1 read + suggest; 2 read, research, draft; 3 side effects through review cards; 4 side effects inside budget and rules);
3. act through the one brain with origin `thread-heartbeat`; results become `move` entries, decisions become asks;
4. budget: `budget_week` against the usage ledger; exhausted -> health `blocked` (reason `budget`) and one ask to raise it;
5. safety: `never` rules checked before each tool call; a live wake is a work-board item (cancel works); a thread cannot raise its own autonomy; Kai may propose `done`, the user confirms below autonomy 4;
6. `proactive.py` stalled-goal trigger is replaced by drift (keep the inbox dedupe key shape); `executive.py`, `observe.py` and `ideas.py` read threads.

## THR-7 Audit and trust
- Per thread: the timeline (THR-2) is the audit trail. `GET /api/threads/{id}/audit` returns entries with actor, origin, session, message, cost; `verify` recomputes the chain and returns `ok` or the first broken entry.
- Global: each mutating action writes an `audit` row (`thread.capture`, `thread.state`, `thread.pursue`, `thread.merge`, `thread.link`, `thread.erase`, `thread.export`, `thread.heartbeat`) with
  target `T-n` and small metadata only (A-X3: never content).
- Cost: usage-ledger rows made for a thread carry its ref (new nullable column via `ensure_column`); thread page shows tokens/cost per week and against budget.
- Undo: entries that changed something carry `undo` (what to restore); undo is itself an entry.
- Export: JSON and Markdown of the whole timeline (with the chain), user-triggered, audited. Erase (user-only) per entry or per thread leaves tombstones.
- Untrusted content is never executed; entries from Kai that quote external text are flagged `refs.untrusted=true`.

## THR-8 Persistence, concurrency, consistency
- All state is in SQLite through `dbcall`; pending offers, asks, focus, wake schedule and `noop_streak` survive restarts. No cloud state.
- `thread.rev` increments on every mutation; writers send the `rev` they read; a stale write returns a conflict and the caller re-reads. User edits win; Kai's in-flight plan re-plans on conflict.
- One write path: `ThreadStore` (`src/kai/threads/`) calls the facet services (`Goals`, `NotesStore`) so old tables never drift; old services are not called directly by new code. A reconcile test compares facets to threads.
- **Facets and status mapping:** the `note` and `goal` rows of a thread are written only by ThreadStore. A thread's state is mapped onto them so existing readers stay correct: note `open|in_progress|done|archived` from state (open or parked -> open or in_progress when a job runs; resolved done -> done; resolved kept or dropped -> archived); goal `active|paused|completed|archived` (open -> active, parked -> paused, resolved done -> completed, kept or dropped -> archived). A reconcile test checks every thread against its facets.
- **No migration:** the database had no notes or goals (verified read-only 2026-12-02), so nothing is migrated, dual-written or kept compatible.
- Entry volume: old moves are compressed into `summary` entries by a weekly job; the chain is over entries, so compression appends a summary and marks covered entries `compressed` (never deletes).
- No runtime flag; rollback is git.

## THR-9 Tracking
Thread list and counts by stage, state, health; `needs_you` count in the sidebar and Today; work-board items carry the thread ref; Activity shows thread events; unified search kind `threads`
(`search_all.py`, old kinds `goals`/`notes` become filters); `chat_share` shares a thread as an attachment; notifications: a new ask, a proposal, a blocked health, a finished run.

## THR-10 UI (`ui/src/features/threads/`, route `/threads`)
- **One sidebar entry "Threads"** (badge = needs you) replacing Goals and Notes; the old pages are deleted when the Threads page lands (PTR-27, PTR-51). One **capture bar** (type, paste URL, voice) on the page, in chat, in the command palette (<kbd>Ctrl K</kbd>).
- **List:** views Needs you / Moving / Kept / Parked / Done / All, filters by intent, tag, link, search; each row: ref, title, stage chip, health chip, last move, next move, conversations count.
- **Detail:** header (title, ref, stage, health, state buttons: Pursue, Park, Resolve, Merge); tabs Timeline (all entries, filter by kind, entry -> chat message), Mandate (outcome, why, done-when, plan editable with owner and veto, autonomy and rules in plain language, budget, cadence, optional hard deadline),
  Evidence (links, notes, runs, documents with relation chips), Chats (all conversations, open one, "New chat about this"), Audit (chain status, cost, export, erase).
- **Today:** "In motion" strip (pursued threads with something to say) and "Needs you" (<= 3 asks).
- No percent bar unless criteria are countable. Empty, loading, error states from `Page`, `Skeleton`, `Empty`; en and bn strings; keyboard operable; `data-theme` tokens.
- Slash list in `Composer.tsx`: `/thread`, `/threads` first; `/note`, `/goal` shown as shortcuts.

## THR-11 Backup and sync (optional, off by default, setting `threads.backup`)
- `vault`: one Markdown file per thread in `threads.vault_dir` (default `~/Kai/threads/`), front matter (ref, stage, state, health, links) + timeline; written on change, debounced; one-way.
- `drive`: the same files in a Google Drive folder "Kai Threads", scope `drive.file` (added to `google/oauth.py` `SCOPES` as `drive.file`; re-consent), explicit connect and switch; one-way; retry with back-off; never blocks capture.
- `tasks`: user-owned dated plan steps and `do` captures sync two-way through `google/tasks.py` (the existing note sync maps to the note facet).
- `private` threads and secrets are never exported; the first enable lists what leaves the machine; each export batch writes an `audit` row.
- Google Keep: not supported (the API is Workspace-only; personal accounts get `invalid_scope`).

## THR-12 API
`GET/POST /api/threads` (list with filters, create), `GET/PUT /api/threads/{id}`, `POST /api/threads/{id}/capture|pursue|stop|park|resolve|reopen|merge|link|ask/{aid}|run`,
`GET /api/threads/{id}/timeline|audit|conversations`, `POST /api/threads/{id}/verify|export|erase`, `POST /api/threads/{id}/discuss`, `GET /api/threads/counts`.
`/api/goals*`, `/api/notes*` and `/api/milestones/*` are replaced by these routes (no views kept).

## THR-13 What each thread surface replaces (no compatibility layer)
| Old | New | Replaced in |
|---|---|---|
| `/note`, `/notes`, `/goal`, `/goals`, `/plan` words | `/thread`, `/threads` (+ hints; old words stay as routing words) | PTR-23 |
| `note_add`, `note_list`, `note_promote_to_task`, `goal_create`, `goal_list`, `goal_add_milestone`, `goal_complete_milestone` and their cards | `thread_*` tools and one card family | PTR-22, PTR-24 |
| `NoteJobControl`, `_goal_command`, `_goals_line`, `note_confirm|decline` shapes | `ThreadControl`, thread handlers | PTR-25 |
| `goals_brief`, `notes_brief`, context sections `goals`, `notes` | `threads_brief`, section `threads` | PTR-21 |
| `/api/goals*`, `/api/notes*`, `/api/milestones/*` | `/api/threads*` | PTR-27, PTR-51 |
| Pages `/goals`, `/notes` (and the notes tab of `/todo`) | `/threads` | PTR-27, PTR-51 |
| `proactive` stalled-goal trigger | heartbeat drift | PTR-42 |

## THR-14 Acceptance and metrics
- Chat: "take a note: ...", "I want to learn Rust", `/thread ...`, `/note ...`, `/goal ...` all produce a thread; follow-ups ("add this to the Rust thread", "back to T-3") work; two threads in one chat and one thread across two chats work.
- Lifecycle: each transition in THR-3 is reachable, audited, undoable, and survives a restart; the chain verifies after an erase.
- Tracking: a thread is findable by ref, search, Today, work board and Activity; cost per thread is visible.
- Safety: zero side effects without a review card (autonomy < 4); budgets enforced; a thread cannot raise its own autonomy; note text cannot steer a run.
- After two weeks of use: captures needing manual filing < 10%; receipt correction rate < 15%; pursued threads with a Kai move in 7 days >= 70%; wake no-op rate < 50% after back-off;
  median time to answer an ask < 1 day; cost per thread per week within budget.
