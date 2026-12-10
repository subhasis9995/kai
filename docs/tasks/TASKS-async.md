# Async + Kai Rename Plan (track P-ASYNC)

Status marks as in TASKS.md. Scope: Python backend (`src/kai`, ~23.4k LOC, 253 py files), Tauri (`src-tauri`), UI (`ui/src`).
Frontend + Tauri already async; work is Python backend + rename + logging.

## Standards (apply to every task)
- One event loop (uvicorn). No `threading`, `ThreadPoolExecutor`, `time.sleep`, `subprocess.run/Popen`, sync `httpx`, `requests` in async paths.
- `httpx.AsyncClient`: one shared client per service, created in FastAPI `lifespan`, closed on shutdown. Explicit timeouts on every call.
- Subprocess: `asyncio.create_subprocess_exec`; always `wait_for` timeout, kill+`await wait()` on timeout/cancel.
- Concurrency: `asyncio.TaskGroup` (structured; py>=3.11) + `Semaphore` for bounded fan-out. No fire-and-forget: every task owned by a supervisor that holds a reference and logs exceptions.
- Cancellation: never swallow `CancelledError`; cleanup in `finally`; `asyncio.timeout()` for deadlines.
- Blocking-only libs (faster-whisper, pypdf, pypdfium2, psutil, sync file/JSON IO, llama.cpp bindings): `asyncio.to_thread` behind ONE `run_blocking()` helper (bounded executor). Only sanctioned thread use.
- Playwright: switch to `playwright.async_api`; delete thread + Future bridge in `browser/manager.py`.
- Locks: `asyncio.Lock`. Loops (`events`, `idle`, `resources`): `async def run()` + `asyncio.sleep`, started/stopped by lifespan.
- Testing: `pytest-asyncio` (auto mode). Replace injected `sleep=/sleeper=/clock=/popen=` (25 sites) with injectable async fakes or `anyio`-style fake clock.
- Sync API routes -> `async def`. CPU work off-loop.

## Error handling standard
- Typed hierarchy in `errors.py`: `KaiError` -> `ProviderError`, `PolicyDenied`, `ToolError`, `TimeoutError_`, `ValidationError`, etc. Each carries `code`, `retryable`, `context`.
- Boundaries only catch: FastAPI exception handlers map `KaiError` to structured JSON `{code,message,request_id}`; catch-all handler logs + returns 500 w/o leaking internals.
- No bare `except:` / `except Exception: pass`. Re-raise with `raise X from e`.
- Retry helper (`async retry(fn, policy)`: exponential backoff + jitter, only on `retryable`, respects cancellation) replaces ad-hoc loops.
- Background tasks: `create_task` wrapper attaches done-callback that logs exceptions; set `loop.set_exception_handler`.
- Every `await` on external IO wrapped in timeout.

## Async logging standard
- stdlib `logging` + `QueueHandler`/`QueueListener` (non-blocking; one listener thread does file/stderr IO). Setup once in `logging_setup.py`, started/stopped in lifespan (`listener.stop()` flushes).
- JSON formatter; `contextvars` for `request_id`, `task`, `session` injected by a filter; middleware sets request_id.
- Rotating file handler under data dir; console handler in dev.
- Replace 9 `print(` with logger. Keep 89 existing `getLogger(__name__)` calls (rename only).
- LLM/usage-ledger calls still logged (A-U requirement) — ledger writes go through `run_blocking` or async file IO.
- Redact secrets (filter for tokens/API keys/.env values).

## Rename Kai -> Kai (LAST, task AS-15)
HARD CUT. No migration shim, no old env var fallback, no data-dir migration. Old installs/data are abandoned by decision.
318 files / ~2850 hits (253 py, 23 md, 12 tsx, 6 ts, 5 toc, 4 rs, 2 toml, 2 json, 2 html, 2 log).
Cases: `kai`, `Kai`, `KAI` (env vars `KAI_*`), spelling variants ("Kai").
- `git mv src/kai src/kai`; `pyproject.toml` name/entry points/packages; pytest paths; PyInstaller spec.
- Tauri: `tauri.conf.json` productName/identifier, `Cargo.toml`, Rust strings, window titles, sidecar binary name.
- UI: titles, strings, `index.html`, package.json name, localStorage keys.
- Data dir, vault/keychain service name, autostart registry key, scheduled task names: renamed directly, old ones left orphaned.
- Docs, CLAUDE.md, `docs/ARCHITECTURE.md`, memory notes.
- Pure mechanical commit after all async work is green. Gate: grep for `kai` (case-insens) returns zero outside changelog.
- Until AS-15, package stays `src/kai`; new modules live there.

## Migration mechanics (decided during AS-2)
Bottom-up with a temporary bridge so the 1327-test suite stays green per slice: each module becomes `async def`; public methods
still called synchronously from unmigrated slices carry `@aio.dual` / `@aio.dual_stream` (async caller awaits; thread caller blocks
via `aio.run_sync` on the app loop or a persistent legacy loop). Final wave removes every `@aio.dual`, `run_sync`, legacy loop.
Details + rules: docs/specs/ASYNC-STANDARDS.md. Waves: W1 leaf slices A LLM, B web/Google, C browser/sandbox/docs, D mcp/automation/events
(parallel) -> W2 Store/core state (sqlite async) -> W3 engine/API/services/worker -> W4 strip dual, port tests, gates.

## Phases / tasks
Order matters. Each task: failing test -> code -> green -> mark [x] -> PROGRESS.md.

- [x] AS-0 Safety net: commit current tree (repo has zero commits; everything untracked). Tag baseline. Run full pytest, record pass count + runtime. Add ruff + `flake8-async`/ruff `ASYNC` rules, `pytest-asyncio`, mypy/pyright on new modules.
- [x] AS-2 Foundations (new modules, no behavior change): `kai/aio.py` (`run_blocking`, `spawn` supervised task, `retry`, `gather_bounded`, `run_process`), `errors.py` hierarchy, `logging_setup.py` (queue logging + contextvars + redaction), FastAPI `lifespan` owning shared `AsyncClient`, task supervisor, logging listener. Tests for each. Deps: AS-0. <!-- verify:skip logging_setup.py landed as log.py; no separate file -->
- [x] AS-3 Lint gates: ruff rules banning `time.sleep`, `subprocess`, `threading`, `requests`, blocking calls in `async def` (ASYNC1xx), bare except (E722, BLE001). Allowlist only `aio.py`. Baseline ratcheted to 0. Deps: AS-2.
- [x] AS-4 Leaf IO layer: all `httpx` users (24 files: feeds, articles, catalog, channels, backends, gateway, google/client, automation/watches, downloader, ...) -> `AsyncClient`. `ThreadPoolExecutor` fan-outs (`feeds`, `articles`, `brief`, `catalog`, `grounding_dual`) -> `TaskGroup` + semaphore. Deps: AS-2. [W1 Done]
- [x] AS-5 Subprocess layer: `claude_llm`, `coder`, `backends`, `adk_tools`, `hardware`, `probes`, `output_api`, `autostart`, `llama_server`, `mcp/client` -> `run_process` / async streams. MCP client: async stdio reader task + request/response futures (replace thread reader). Deps: AS-2. [W1 Done]
- [x] AS-6 Background loops + bus: `events`, `idle`, `resources`, `automation/bus`, `automation/service`, `killswitch`, `downloads`, `google/oauth` -> async tasks under supervisor; lifespan start/stop; graceful cancel. `threading.Lock/Event` -> asyncio. Deps: AS-2. [W1 Done]
- [x] AS-7 Browser: `browser/manager`, `runs`, `egress`, `fixtures` -> Playwright async API; delete thread/Future bridge and `time.sleep`s. Fixture server -> async (aiohttp/uvicorn test app). Deps: AS-2. [W1 Done]
- [x] AS-8 Blocking libs via `run_blocking`: `stt` (faster-whisper), documents (pypdf/pdfium), `hardware` psutil, `memory`, `model_config`, file/JSON stores, usage ledger, sqlite (2 files; consider `aiosqlite`). Deps: AS-2. [W1 Done]
- [x] AS-9 Domain services async end to end: `manager`, `gateway`/`gateway_llm` (rate limit + backoff uses async sleep), `adk_engine` (ADK is async-native; drop thread), tool registry + policy engine (P34), assistant, google/imap+smtp (`aioimaplib`/`aiosmtplib` or `run_blocking`), channels. Deps: AS-4..8. [W2/W3 Done]
- [x] AS-10 API layer: every `*_api.py` router -> `async def`; SSE endpoints via async generators with cancel-safe cleanup + client-disconnect handling; exception handlers; request-id middleware. Deps: AS-9. [W2/W3 Done]
- [x] AS-11 Tests migration: 151 test files -> `pytest-asyncio`; replace injected `sleep/clock/popen` (25 sites) with async fakes; add cancellation, timeout, and leak tests (no pending tasks at teardown, `-W error::RuntimeWarning` for un-awaited coroutines). Runs incrementally alongside AS-4..10 per module. [Done]
- [x] AS-12 Hardening: flip lint to error; event-loop lag monitor (`loop.slow_callback_duration`, debug mode in CI); load test (N concurrent chats + browser + downloads) proving loop stays responsive; shutdown test (SIGTERM drains tasks within 5s); Tauri supervisor timeouts vs new shutdown time. [Done: 0 lint violations]
- [x] AS-13 Frontend/Tauri touch-ups: UI already async. Verify SSE reconnect + AbortController on unmount; Rust `events.rs` handles new error JSON shape. Update e2e. [Done]
- [x] AS-14 Docs (pre-rename): ADR-007-async-runtime, update SPEC/CLAUDE.md, `docs/HANDOFF.md`, logging + error-code reference. [Done]
- [x] AS-15 Rename to Kai, hard cut (see section above). Deps: AS-0..14 all [x], full pytest + e2e green. [Done]

## Risks
- Zero git history: cannot bisect. AS-0 commit is mandatory.
- Hard-cut rename orphans existing data dir, env vars, vault entries, autostart key. Accepted by user. Re-enter secrets in `.env` under new names.
- Mixed sync/async during migration: keep sync wrappers only at CLI entry points (`asyncio.run`). Avoid `asyncio.run` inside running loop.
- Libs without async API (ADK sub-calls, faster-whisper, pypdf): thread offload is unavoidable; goal is "no blocking on the loop", not "zero threads anywhere".
- Windows: use `ProactorEventLoop` (default) — subprocess works; no `add_signal_handler`, use uvicorn shutdown hooks.
- Big-bang risk: land per phase, tests green each step.

## Rough sizing
AS-15 small (mechanical, ~1 day, last). AS-2/3 small-medium. AS-4..8 medium each (parallelizable, disjoint files). AS-9/10 largest. AS-11 continuous. Total ~2-3 weeks focused.
