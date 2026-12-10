# TASKS — Personal Notes & Tasks Automation Track (PNT-Series)

Same protocol as `CLAUDE.md` (`[ ]` todo, `[~]` in progress, `[x]` done; strict TDD; log to `PROGRESS.md`; update `NEXT`).
Specs: `docs/specs/SPEC-notes-tasks.md`.  
Rationale: `docs/decisions/PLAN-agent-work-hub-and-blog-writer.md` & `docs/decisions/ADR-017-blog-writer-and-agent-tasks.md`.

## Definition of Done for EVERY task here
- Strict TDD: failing test, then code, then green, then `[x]` here, then a `PROGRESS.md` line, then `NEXT`.
- Every model call goes through the gateway.
- A new model/tool caller is classified in `tests/test_one_door.py`; a new `status` table in `tests/test_work.py`.
- Zero new ruff findings in touched files.

---

## Phase N0 — Storage & Google Tasks Sync
- [x] PNT-01 · Database schema and store `src/backend/kai/notes/store.py` + tests `tests/test_notes_store.py`.
- [x] PNT-02 · Enhance Google Tasks provider in `src/backend/kai/google/tasks.py` to support `notes` details + tests in `tests/test_google_tasks_notes.py`.

## Phase N1 — Tools & One-Brain Integration
- [x] PNT-03 · Note management tools (`note_add`, `note_list`, `note_promote_to_task`) in `src/backend/kai/notes/tools.py` + tests `tests/test_notes_tools.py`. <!-- verify:skip file removed or named by a short path -->
- [x] PNT-04 · Action triggers: `note_to_blog` and `note_to_study` connecting notes to agent pipelines + tests `tests/test_notes_actions.py`.
- [x] PNT-05 · Catalog cards and slash hints (`/note`, `/notes`) in `src/backend/kai/onebrain/` + routing golden set `tests/golden/routing_notes.jsonl` + tests `tests/test_notes_routing.py`.
- [x] PNT-06 · Classification in `tests/test_one_door.py` and `tests/test_work.py`.

## Phase N2 — HTTP API & Unified UI Hub
- [x] PNT-07 · FastAPI endpoints `/api/notes` (list, add, update, delete, promote, action) in `src/backend/kai/notes/api.py` + tests `tests/test_notes_api.py`.
- [x] PNT-08 · Upgrade UI route `src/ui/src/routes/Todo.tsx` with unified tabs (Tasks, Notes & Bookmarks, Agent Jobs) and 1-click execution buttons.

## Phase N3 — Trackable promotion (review 2026-10-10)
- [x] PNT-09 · A promoted note gets a chat (`make_session`) and does not start a second job while its linked job runs (`trigger_note_action`) + tests in `tests/test_notes_actions.py`.
- [x] PNT-10 · `/api/notes` returns the live `job` state (work board) for notes with a linked job; Todo notes tab shows it + tests in `tests/test_notes_api.py`, `Todo.test.tsx`.
- [x] PNT-11 · A note taken in a chat stays in that chat: saved with its exact links and chat (`note.session`, `note.pending`), Kai offers the blog/course, a yes starts it in the same chat with the stage card (`_note_shape`, `run_note_command`, `trigger_note_action(session=)`), a no keeps the note, `notes.auto_start` setting skips the question; the blog reads the saved links first (`sources`, `web_fetch_fn`). Tests `tests/test_notes_chat.py`.

## Phase N4 — Notes hub (plan approved 2026-10-10)
- [x] PNT-12 · `notes/kinds.py` (`classify_note`, `parse_do_on`) + store lifecycle columns, filters, counts, reconcile + tests (`test_notes_kinds.py`, `test_notes_store.py`).
- [x] PNT-13 · `start_note` (own chat, any kind, idempotent) + `completing` hook + tests `test_notes_start.py`.
- [x] PNT-14 · Chat: pending wording, decline sets `do_on`, offers for stock/research/app, brain handles non-blog notes in the same chat + `test_notes_chat.py`.
- [x] PNT-15 · API: filters, counts, start, status, goal link, sync flag; goals links resolve notes + `test_notes_hub_api.py`, `test_automation_service.py`.
- [x] PNT-16 · UI `/notes` screen, sidebar entry, goal card notes + `Notes.test.tsx`.
- [x] PNT-17 · Live check with Ollama + Claude (see PROGRESS).
- [ ] PNT-18 · Reminders/notification when `do_on` arrives (out of scope for now; the date only filters "Due today").
