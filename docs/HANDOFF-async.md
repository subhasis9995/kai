# HANDOFF — Async runtime (updated 2026-12-03)

The async migration (track P-ASYNC, tasks AS-0 to AS-15 in `docs/tasks/TASKS-async.md`) is **finished**. The backend runs on one asyncio event loop, the package was renamed to `kai` as the last
step, and the decision is recorded in `docs/decisions/ADR-007-async-runtime.md`. This note is for whoever writes or reviews backend code now.

## Read first

1. `docs/specs/ASYNC-STANDARDS.md`: the rules and the toolkit.
2. `src/kai/aio.py`, `net.py`, `runtime.py`, `log.py`: the foundations. Change them rarely and with tests.
3. `docs/ARCHITECTURE.md` section 9: how the async runtime fits the rest of the system.

## State

| Item | State |
|---|---|
| Migration AS-0..AS-15 | done, including the rename to `kai` |
| Event loop | one loop (uvicorn); background work runs as supervised tasks (`aio.TaskSupervisor`, `aio.periodic`) |
| Blocking work | only through `aio.run_blocking` (bounded executor) or `aio.run_process`; the one sanctioned logging thread is the `QueueListener` in `log.py` |
| Lint gate | ruff rules `ASYNC`, `TID251` ban `time.sleep`, `subprocess.*`, `threading.Thread/Timer`, `ThreadPoolExecutor`, `requests`, `sqlite3.connect` outside the allowed modules (`pyproject.toml`, `tests/test_lint_gate.py`) |
| Bridge scaffolding | 317 `@aio.dual` decorators and about 49 `xcall` call sites still exist so a few synchronous callers keep working. A ratchet (`tests/test_debt_ratchet.py`) stops the count from growing |
| Broad handlers | 422 `except Exception` in `src/kai`; the same ratchet holds the count |
| Tests | async tests use `pytest-asyncio` in auto mode; the full suite passes (4431 tests, 8 skipped, live tests deselected) |

## Working rules in short

- New code is plain `async def`. Do not add `@aio.dual` to new code; use it only when a synchronous caller you cannot convert yet needs the method.
- Never block the loop: sync SQLite, CPU-heavy or file work from async code goes through `aio.run_blocking`; subprocesses through `aio.run_process`.
- `CancelledError` is never swallowed. Streams close their upstream in `finally`. Every task goes through a `TaskSupervisor`.
- Long-lived shared objects must not hold loop-bound locks or queues (tests use several loops): create them per running loop or use a single owner task with a queue.
- Typed `errors.AppError` subclasses with a correct `retryable`; chain with `raise X(...) from e`.
- Every model call goes through the gateway and usage ledger; every side effect through the ToolRegistry and policy.

## What is left (optional cleanup)

1. Remove `@aio.dual` module by module: convert the remaining synchronous callers to `await`, then lower `BASELINE_DUAL` in `tests/test_debt_ratchet.py`.
2. Narrow broad `except Exception` handlers to the errors that can really happen, then lower `BASELINE_EXCEPT`.
3. Replace the `xcall` and `aw` helpers with plain awaits once no sync caller is left.
4. Keep an eye on event-loop lag with the debug-mode slow-callback monitor when adding hot-path work.

## Gotchas

- Starlette's `TestClient` without a `with` block creates a new loop for each request: do not share loop-bound objects across requests in tests.
- Python 3.14 in `.venv`: `asyncio.iscoroutinefunction` is deprecated; use `inspect.iscoroutinefunction`.
- `RuntimeWarning: coroutine ... was never awaited` means a synchronous caller got a coroutine; treat it as a bug (run tests with `-W error::RuntimeWarning` when touching bridged code).
- Windows plus Git Bash: Python heredocs can corrupt `\n` in strings; use the Write or Edit tools for files with escapes.
