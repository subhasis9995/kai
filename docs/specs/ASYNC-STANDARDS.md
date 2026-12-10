# Async standards — READ BEFORE TOUCHING CODE

Goal: the Python backend is async-native. One event loop (uvicorn). No threads except the sanctioned ones below.
Foundation modules (change rarely, with tests): `src/kai/aio.py`, `net.py`, `runtime.py`, `log.py`, `errors.py`.

## Toolkit (`kai.aio`, `kai.net`)
| Need | Use |
|---|---|
| HTTP | `net.client()` (shared `httpx.AsyncClient` per loop). Explicit `timeout=` on every call. Streaming: `async with c.stream(...)` + `aiter_lines()`. Special policy (no-redirect, proxy): `net.new_client()` and `await aclose()` you own. |
| Subprocess | `await aio.run_process([...], timeout=, input=, env=, cwd=)` -> `ProcResult(returncode, stdout, stderr)`. Long-lived child: `asyncio.create_subprocess_exec`, read via streams, kill+`await wait()` in `finally`. |
| Blocking lib / disk IO (faster-whisper, pypdf, pdfium, psutil, sync file writes, ctypes/win32) | `await aio.run_blocking(fn, *a)` — the ONLY sanctioned thread hop. Keep the blocking function pure/sync. |
| Fan-out | `await aio.gather_bounded(coros, limit=N, return_exceptions=...)` (TaskGroup inside). Never `ThreadPoolExecutor`. |
| Background loop/task | `sup.spawn(coro, name)` on a `TaskSupervisor`; loops via `aio.periodic(fn, interval, stop=event)`. Never `threading.Thread`, `Timer`, `time.sleep`. |
| Retry | `await aio.retry(fn, attempts=, base=, retry_on=)`; only retries errors with `.retryable`. |
| Deadline | `async with asyncio.timeout(s):` or `asyncio.wait_for`. |
| Sleep | `await asyncio.sleep`. Inject a fake `sleep` only when a test needs deterministic time. |

## Rules
1. Never block the loop: no `time.sleep`, `subprocess.*`, `requests`, sync `httpx`, `sqlite3`, big file IO, `Thread.join`, `Lock.acquire()` in `async def`. `ruff check src` enforces (see `[tool.ruff]`; count only goes down — `tools/lint_baseline.txt`, lower it when you fix violations).
2. `CancelledError` is never swallowed. `except Exception` does not catch it (3.8+), but never write `except BaseException` without re-raising. Cleanup in `finally` / `async with`. Children/tasks/streams you open, you close.
3. No fire-and-forget: every `create_task` goes through a `TaskSupervisor` (or is awaited/TaskGroup'd).
4. Locks/queues/events created in `__init__` of long-lived shared objects must not be loop-bound (tests use several loops): create lazily per running loop, or prefer lock-free designs (single owner task + `asyncio.Queue` created inside the owner). `threading.Lock` is fine for tiny non-awaiting critical sections on shared data.
5. Errors: raise typed `errors.AppError` subclasses (`ProviderDown`, `Timeout`, `Validation`, ...) with `retryable` set correctly; chain with `raise X(...) from e`. Catch only what you can handle; no bare `except:`, no silent `except Exception: pass` — log with `log.exception`/`log.warning(..., exc_info=True)` or re-raise. Map `httpx.TimeoutException -> Timeout`, `httpx.HTTPError -> ProviderDown/ExternalServiceError`, `asyncio.TimeoutError -> Timeout`. Boundaries (FastAPI handlers in `errors.install_handlers`) turn them into JSON; internals never leak.
6. Logging: `log = logging.getLogger("kai.<mod>")` (already async via QueueHandler; safe to call anywhere, never blocks). No `print`. Structured fields: `log.info("...", extra={"ctx": {...}})` / `log.event`. Never log secrets/message bodies (`log.redact` runs, but don't rely on it). Log at boundaries: external call failed, retry, task failed, state transition — not per-line noise.
7. Every external LLM call must still go through the usage ledger (A-U) and every side effect through ToolRegistry + policy (P34). Do not bypass.
8. Streams: async generators must close upstream resources in `finally` and tolerate `aclose()` at any yield.
9. Type hints on new public async APIs; docstring states blocking/cancellation behaviour when non-obvious.

## The `@aio.dual` bridge (scaffolding that is being removed)
The migration is finished (see `docs/HANDOFF-async.md`). A few public methods still carry `@aio.dual` so synchronous callers keep working:
```python
from .. import aio
@aio.dual              # async caller: `await obj.ask(...)`; plain-thread caller: blocks and returns the value
async def ask(...): ...
@aio.dual_stream       # async generator: `async for x in obj.stream()` or legacy `for x in obj.stream()`
async def stream(...): yield ...
```
- New code is plain `async def`. Do not add `@aio.dual` to a method whose callers are all async.
- Inside async code call other async code with plain `await` (never `run_sync` on the loop; it raises). `aio.run_sync(coro)` is for worker threads only.
- When you convert the last synchronous caller of a bridged method, drop its decorator and lower `BASELINE_DUAL` in `tests/test_debt_ratchet.py`.
- Keep DI seams (constructor args like `sleep=`, `clock=`, `popen=`) and give them async-compatible fakes (`async def fake_sleep`) so tests stay deterministic.

## Tests
- `pytest-asyncio` runs in auto mode: just write `async def test_...`. Fixtures that need the loop are `async def` fixtures.
- Test the real path with `await`. Add tests for timeout, cancellation (a cancelled task kills its child and closes its stream) and resource leaks when you add IO.
- `RuntimeWarning: coroutine ... was never awaited` is a bug (a sync caller got a coroutine). Run with `-W error::RuntimeWarning` when touching bridged code.
- Run the tests of the module you changed plus anything importing it (`grep -rl "<module>" tests`), then the full suite before you finish.
