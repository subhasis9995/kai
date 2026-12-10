# SPEC — Personal Notes & Tasks Automation Track (NT-*) · PNT-Series

Goal: A unified Mind & Action Hub where the user captures raw thoughts, voice notes, and URL links via Chat or quick intake. AI extracts structured titles, bodies, and tags; user reviews before commit; items sync bidirectionally with Google Tasks; and any note can launch an autonomous agent workflow (Technical Blog, Study Course, Deep Research).

Tasks: `docs/tasks/TASKS-notes-tasks.md`.  
Rationale: `docs/decisions/PLAN-agent-work-hub-and-blog-writer.md` & `docs/decisions/ADR-017-blog-writer-and-agent-tasks.md`.  
Code: `src/kai/notes/`, `src/kai/google/tasks.py`, `src/kai/automation/todo.py`.  
UI: `ui/src/routes/Todo.tsx` (upgraded into unified Notes & Tasks Hub).

---

## NT-1 Data Model (`kai.notes.store`)
SQLite table `note`:
- `id` TEXT PRIMARY KEY (e.g. `note_abc123`)
- `title` TEXT NOT NULL
- `body` TEXT NOT NULL DEFAULT ''
- `urls` TEXT NOT NULL DEFAULT '[]' -- JSON array of URLs mentioned
- `tags` TEXT NOT NULL DEFAULT '[]' -- JSON array of tags
- `source` TEXT NOT NULL DEFAULT 'chat' -- 'chat' | 'voice' | 'link' | 'api'
- `pinned` INTEGER NOT NULL DEFAULT 0
- `google_task_id` TEXT NOT NULL DEFAULT '' -- link to Google Task counterpart if synced
- `linked_job_id` TEXT NOT NULL DEFAULT '' -- reference to generated blog, study course, or research run
- `linked_job_kind` TEXT NOT NULL DEFAULT '' -- 'blog' | 'study' | 'research'
- `created_at` TEXT NOT NULL
- `updated_at` TEXT NOT NULL

Guard: `tests/test_work.py` classification for `note` (classified under `NOT_JOBS` since it is persistent user knowledge, not a background worker).

---

## NT-2 Google Tasks Sync Enhancement
- Google Tasks entries support a `notes` string field.
- Enhance `TasksProvider.create_remote` and `TasksProvider.update_remote` in `src/kai/google/tasks.py` to optionally accept and synchronize `notes` text.
- Synchronize notes with Google Tasks (either directly linked or within the default list).

---

## NT-3 AI Intake & Structuring (`kai.notes.tools`)
- Tools registered in `ToolRegistry`:
  - `note_add(title: str, body: str = "", urls: list[str] = [], tags: list[str] = [])`: Add a new note.
  - `note_list(tag: str = "", query: str = "")`: List notes with optional filtering.
  - `note_promote_to_task(note_id: str, due: str = "")`: Convert a note into an actionable to-do synced with Google Tasks.
  - `note_to_blog(note_id: str)`: Trigger the Technical Blog Writer skill on the note's subject/links.
  - `note_to_study(note_id: str)`: Trigger the Study Course skill on the note's subject/links.
- Capability cards in `src/kai/onebrain/catalog.py`:
  - `note_add`, `note_list`, `note_to_blog`, `note_to_study`.
  - Triggers in English and Bengali.

---

## NT-4 Unified UI Hub (`ui/src/routes/Todo.tsx` / Notes View)
- Tabs:
  1. **Personal Tasks**: Checkbox list, due dates, synced with Google Tasks.
  2. **Notes & Bookmarks**: Card grid/list with extracted link chips, body markdown, and action buttons (`[Write Blog]`, `[Study Course]`, `[Make Task]`).
  3. **Agent Work**: Summary of active background runs and reviewable drafts.

---

## NT-5 Notes as a trackable inbox (PNT-12..PNT-18)
- `note.status`: `open` (pending) -> `in_progress` (a chat/job exists) -> `done` -> `archived`; `note.kind` (blog | study | stock | research | app | other, rules in `notes/kinds.py`), `note.do_on` (day to start, YYYY-MM-DD), `note.done_at`, `note.session` (the chat of the note), `note.pending` (an action Kai offered in chat and waits a yes/no on).
- Chat: `take a note: ...` saves the note in that chat with its exact links and offers to start it (yes starts it in the same chat; no / "tomorrow" leaves it pending and sets `do_on`). `notes.auto_start` setting starts without asking.
- Start (`POST /api/notes/{id}/start`, `notes.actions.start_note`): runs in the note's own chat (new chat only for a note made on the page): blog/study start their pipeline with the progress card, any other kind is posted as the first message of a normal brain turn. Idempotent while the job runs.
- A finished job marks its note done (`actions.completing`, `NotesStore.reconcile`).
- `/api/notes?status=&kind=&due=today`, `/api/notes/counts`, `POST /{id}/status|goal`; a note carries `sync` (synced | local), `goal`, `job`.
- Goals link notes through `goal_link` kind `note`; `GET /api/goals/{id}/links` returns them.
- UI `/notes`: Pending / In progress / Done / All with counts, Due today and kind filters, grouped by day taken, Google sync chip, Start / Open chat / Mark done / Reopen / Archive / Do on / Goal.
