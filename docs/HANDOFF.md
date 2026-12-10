# HANDOFF — Kai (updated 2026-12-03)

Read this first in a fresh session, then follow the resume protocol in `CLAUDE.md` (it points at `docs/tasks/PROGRESS.md` and the track task files).
The system itself is described in `docs/ARCHITECTURE.md`.

## What Kai is

A local-first personal AI co-worker for Windows: a Tauri desktop shell, a React UI and a Python (FastAPI + asyncio) backend with one brain, gated tools, durable long jobs and a memory that learns.
Product name: **Kai**. Python package `kai` in `src/kai`, env prefix `KAI_`, window title and bundle id `com.jinglemind.kai`.

## Getting started

| Need | Command |
|---|---|
| Fresh checkout | `setup.cmd` (Windows) or `scripts/setup.sh`; run with `--dry-run` first. Guide: `docs/guides/setup.md` |
| Python tests | `.venv\Scripts\python -m pytest` (full run about 30 minutes; faster lanes: `scripts/test_lane.py fast`) |
| UI checks | `cd ui; npx tsc -b; npx eslint src; npx vitest run` |
| UI end to end | `cd ui; npx playwright test` (needs the browsers installed) |
| Run server and worker | `.venv\Scripts\python -m kai serve` (web UI at http://127.0.0.1:8787/app; start Ollama first or use `tools\kai.cmd`); `python -m kai work` runs only the worker; `python -m kai doctor` probes connections |
| Run the desktop app | `cd src-tauri; cargo tauri dev` (build the UI first: `cd ui; pnpm build`), or `launch-desktop.bat` for an already built debug exe |
| Regenerate UI types | `.venv\Scripts\python tools\gen_types.py` (writes `ui/src/api/schema.ts`; a test fails if it is stale) |

Python venv is `.venv` (uv, Python 3.11+). Runtime state (SQLite, models, workspace) lives in the hidden `.kai/` folder. Secrets are in `.env` (gitignored; see `.env.example`). Live tests (real models, cost money) are marked `live` and deselected by default.

## Verified state (2026-12-03)

- Python: 4431 passed, 8 skipped, 8 deselected (live), 0 failed.
- UI: vitest 366 of 366, `tsc -b` clean, `eslint src` clean.
- Playwright: 82 of 82 specs in `ui/e2e` pass (Edge channel, API mocked). Specs for surfaces that were folded into other pages (goals, inbox, finance, sidebar entries for Browser, Computer and Documents) were rewritten or removed; the Apps & Tools page now links to those pages.
- Nothing from this review pass is committed yet; review the diff and commit in slices.

## Where things are

| Area | Location |
|---|---|
| Backend | `src/kai/` (top-level modules plus sub-packages: `automation`, `blog`, `browser`, `build`, `desktop`, `documents`, `finance`, `google`, `host`, `mcp`, `notes`, `onebrain`, `research`, `sandbox`, `stockreview`, `study`, `threads`) |
| UI | `ui/src/` (`routes`, `features`, `components`, `api`, `lib`, `store`) |
| Desktop shell | `src-tauri/src/` (`lib.rs`, `supervisor.rs`, `api.rs`, `events.rs`) |
| Prompts and skills | `prompts/*.md`, `skills/*/SKILL.md` |
| Tests | `tests/` (no `__init__.py`; golden routing sets in `tests/golden/`), `ui/e2e/` |
| Tools and scripts | `tools/` (bench, type generation, progress verification), `scripts/` (setup, test lanes) |
| Docs | `docs/ARCHITECTURE.md`, `decisions/` (ADRs), `specs/`, `tasks/`, `analysis/`, `guides/`, `eval/`, `security/` |

## Open work (all need the user, a real account or real money)

- Live acceptance: Claude Code delegate (PX-30), external Claude Code over MCP (PX-31), mail sync with a real Gmail or IMAP mailbox (PMS-13, `docs/guides/manual-test-mailsync.md`), study course (PST-80..83), deep research (PR-13b), browser flow (PB-25..28), one-brain acceptance (PO-71), hardening acceptance (PH-42), build end-to-end run (PBD-30, `KAI_LIVE_BUILD=1`).
- Open product items: stock review PS-20 (bank NPA figures), PS-21 (UI card), PS-22 (watchlist); answer view PV-24 and PV-30; threads track PTR-40..53 (heartbeat, vault backup, Drive export, switching the remaining consumers; tasks in `docs/tasks/TASKS-threads.md`); chat health PCH-09.
- Debt: see section 15 of `docs/ARCHITECTURE.md` (broad exception handlers, `@aio.dual` scaffolding, phase-named modules).
- The latest NEXT line is the last line of `docs/tasks/PROGRESS.md`.

## Rules for every new task (definition of done)

1. TDD: write the failing test, make it pass, then mark the task `[x]` in its task file and append a line to `PROGRESS.md`.
2. A tool is registered with a risk tier and goes through the Executor and policy; never call a provider, browser or shell directly.
3. Typed errors from `errors.py`; audit records names and sizes, never argument values; no secrets in logs.
4. Every model call goes through the gateway and the usage ledger; a new model or tool caller must be classified in `tests/test_one_door.py`.
5. A new capability needs a catalog card (`onebrain/catalog.py`) and golden routing rows; a new user-facing tool needs a card or a `LOOP_ONLY` entry.
6. A new table with a `status` column must be classified in `tests/test_work.py`.
7. UI work includes loading, empty and error states.
8. Before stopping, set the task to `[~]` with a note and update NEXT; state lives in files, not in chat.

## Gotchas

- Windows plus Git Bash: Python heredocs can turn `\n` inside strings into real newlines; use the Write or Edit tools for files that contain escapes.
- `tests/` has no `__init__.py` and no shared conftest; some tests import siblings. Browser fixture-site state is module-scoped: reset it per test.
- Do not add roles to `model_config.ROLES` or change `KIND_TO_ROLE` without updating the tests that assert the exact sets.
- Windows sandbox: the AppContainer needs `LOCALAPPDATA` in the environment; files moved in from temp lack the container ACL (call `refresh_access`).
- Playwright: `.check()` fails when state is server-driven, use `.click()` plus `toBeChecked`; duplicate element ids across forms break label scoping (use `useId`).
- UI tests run with one jsdom per file; async waits are 10 s (`ui/src/test/setup.ts`) because the suite runs in parallel.
- Python 3.14 in `.venv`: use `inspect.iscoroutinefunction`, not the asyncio one.
- Ollama runs at `localhost:11434`; one local model is resident at a time.
