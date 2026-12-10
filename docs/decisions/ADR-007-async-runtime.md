# ADR-007: Async Native Runtime & Concurrency Model

- **Status**: Accepted
- **Date**: 2026-09-27
- **Context**: 
  The backend previously mixed synchronous blocking operations, ad-hoc worker threads, `subprocess.run`, and synchronous `httpx` within FastAPI route handlers. This caused thread starvation, event loop lag, and potential race conditions. A unified, fully asynchronous architecture was required across the entire Python backend.

## Decisions

1. **Single Event Loop Architecture**:
   - The entire server runs on a single event loop managed by Uvicorn.
   - All FastAPI route handlers and domain services are `async def`.
   - Streaming SSE endpoints use native asynchronous generators guarded by `async with aclosing(gen):` to guarantee graceful cancellation and partial state persistence when clients disconnect.

2. **Sanctioned Concurrency Primitives (`kai.aio`)**:
   - **Blocking IO Offload**: Any blocking or CPU-bound library (`faster-whisper`, `pypdf`, `pypdfium2`, SQLite connection transactions) must be invoked through `aio.run_blocking(fn, *args)` on a bounded `ThreadPoolExecutor` with contextvars preserved.
   - **Subprocesses**: All subprocesses use `aio.run_process` (`asyncio.create_subprocess_exec`), which enforces explicit timeouts and guarantees child termination (`proc.kill()`) on timeout or task cancellation.
   - **Background Tasks**: Tasks must be spawned via `aio.TaskSupervisor` (or have explicit error-logging done-callbacks attached) to prevent fire-and-forget silent task failures.
   - **Bounded Fan-Out**: Concurrent tasks use `aio.gather_bounded` backed by `asyncio.TaskGroup` and semaphores.

3. **Store Concurrency (`Store.a` and `Store.atx`)**:
   - Direct database access from async code is executed via `await store.a.<method>()` or atomic transaction blocks `await store.atx(fn)`.
   - Under the hood, operations hop to the blocking pool to safely share the SQLite connection while honoring WAL concurrency.

4. **Resilient Sync Bridge (`@aio.dual` and `aio.run_sync`)**:
   - Legacy sync callers and test harnesses call dual-annotated functions via `aio.run_sync`.
   - `run_sync` captures `BaseException` (such as `KeyboardInterrupt`) and delivers it through a concurrent future without leaking into `loop.run_forever()`, ensuring the background loop thread remains healthy across test runs and simulated interrupts.

5. **Non-Blocking Observability**:
   - Logging uses stdlib `QueueHandler` and a background `QueueListener` thread. Context filters automatically attach `request_id`, `session_id`, and `task_id` without blocking requests.

## Consequences

- **Safety**: 1,500+ unit, integration, and e2e backend tests pass with zero `RuntimeWarning` un-awaited coroutines and zero loop-blocking lint errors.
- **Responsiveness**: Fast event loop processing (< 50ms first-token latency, sub-second browser cold starts).
- **Graceful Shutdown**: Server shutdown signals reliably cancel and drain background tasks within 5 seconds without resource leaks.
