# Kai — Specification (spec-driven)

Source: `docs/ARCHITECTURE.md`. Each requirement has ID, testable acceptance criteria (AC). Tasks in `docs/tasks/TASKS.md` reference these IDs. Change spec first, then tasks, then code.

Version: 0.1 · Date: 2026-09-24

## 0. Decisions (ADR-lite)
| ID | Decision | Why |
|----|----------|-----|
| D1 | Language: Python 3.13 | ADK is Python-native; work is IO-bound (LLM/CLI/network) so Rust gives no speed win; Rust not installed. Revisit only for hot paths. |
| D2 | Env: `uv` venv at `.venv`, deps in `pyproject.toml` | uv present, fast, reproducible via lockfile. |
| D3 | All state local: SQLite `data/kai.db`, files in repo folder | No cloud memory; survive reinstall of cloud tools. |
| D4 | Secrets in `.env` only (gitignored); `.env.example` committed | User pastes Google API key. |
| D5 | Local LLM via Ollama (+LiteLLM). Model chosen by benchmark (T-P1) | Arch doc caveat on weak tool calling. |
| D6 | Coder = `claude` / `gemini` CLI, headless mode via subprocess | Both installed locally (claude 2.1.263, gemini 0.55.1). |
| D7 | Stop/resume: every task state persisted to SQLite + TASKS.md checkboxes | Requirement: stoppable, resumable, trackable. |
| D8 | Skill index: in-process cosine over embeddings (Ollama `nomic-embed-text` in prod, hash embedder offline/tests), not sqlite-vec | sqlite-vec extension loading on Windows is fragile; skill count small. Revisit at scale. |
| D9 | State machine adds Running -> AwaitingApproval | Coder can hit a risky action mid-run, not only at Review (arch doc diagram only had Review -> AwaitingApproval). |
| D10 | Local model = router/orchestrator only. Claude does task breakdown (tags each step `heavy`/`soft`), all code review, and skill drafting. Supersedes arch-doc table where Reviewer/Reflector were local. | Small local model cannot judge Claude-written code (observed: nagging reviewer loop). User decision 2026-09-24. |
| D11 | Weight decided at runtime: Claude's plan JSON carries `weight` per step; dispatcher routes on it; untagged/invalid -> `heavy` (safe default). | Decision must be dynamic, not hard-coded. |

## 1. Non-functional (NFR)
- NFR-1 Local persistence: no feature depends on cloud-stored memory. AC: deleting all cloud accounts loses only paid model access.
- NFR-2 Resumable: kill process at any point; restart resumes from last completed step. AC: test kills mid-task, resumes, no duplicate side effects.
- NFR-3 Traceable: every task run has full trace in DB.
- NFR-4 Secrets never logged or committed. AC: test greps logs/repo for key pattern.
- NFR-5 TDD: no production code without a prior failing test (except scaffolding).
- NFR-6 Windows 11 first-class (paths, subprocess, `.ps1` shim for gemini).

## 2. Functional requirements
### Environment & connectivity (E)
- **E-1** `uv` venv + pyproject; `python -m kai doctor` runs all checks. AC: exit 0 when all OK, non-zero + readable table otherwise.
- **E-2** Config loader reads `.env`; missing optional keys warn, missing required keys fail. AC: unit tests with temp env.
- **E-3** Claude CLI probe: binary found, version, headless round-trip (`claude -p "reply OK"`). AC: returns text containing OK; timeout handled.
- **E-4** Gemini CLI probe: same, headless (`gemini -p`). Handles `.ps1` shim on Windows.
- **E-5** Ollama probe: server up, model present, chat round-trip, embedding round-trip.
- **E-6** Google API key probe: minimal Gemini API call via ADK/LiteLLM. Skipped (not failed) if key empty.
- **E-7** Probes have `--mock` mode so tests never spend money or need network.

### Tasks & state (T)
- **T-1** Task model: id, channel, sender, message, status, plan, result, cloud_tokens, created_at, done_at. Statuses: Queued, Planning, Running, Review, AwaitingApproval, Done, Failed (arch §4 state machine).
- **T-2** Illegal status transitions rejected. AC: table-driven test of full transition matrix.
- **T-3** `trace_step` persisted per Thought/Action/Observation.
- **T-4** Checkpoint per plan step; `resume(task_id)` continues from last completed step.
- **T-5** Cloud token/cost accounting per Task; budget check before coder call.

### Skills & learning (S)
- **S-1** Skill folder format: `SKILL.md` + `meta.json`; statuses draft/active/archived.
- **S-2** `list_skills(query)` top-3 active via sqlite-vec; drafts never returned.
- **S-3** `load_skill(name)` returns SKILL.md + linked lessons.
- **S-4** Reflector writes lessons after every Task; drafts skills.
- **S-5** Sandbox test of draft skill; approval gate; version bump + diff.
- **S-6** Retire rule: success <60% over 10 uses or unused 90 days.
- **S-7** Imported/external skills quarantined + injection scan.

### Agents (A)
- **A-1** Manager LlmAgent (ReAct) with plan-first instruction.
- **A-2** Coder wraps claude/gemini CLI; git branch per Task; no force-push; approval for delete/deploy.
- **A-3** Reviewer agent; fix loop bounded (max N).
- **A-4** Model benchmark: 10 sample tasks on candidate local models; fallback Manager on Claude if fail.

- **A-5** Planner (Claude, sonnet-5 low) returns JSON steps `{step, weight: heavy|soft, why}`. AC: invalid JSON -> one retry -> fallback all-heavy.
- **A-6** Dispatcher: heavy -> Claude Code; soft -> local model. Each step's route recorded in trace.
- **A-7** Reviewer = Claude, fed real evidence (changed files diff + test output), not just step summaries.
- **A-8** Reflector drafts lessons/skills via Claude; local model only formats/queues.

### Channels & gateway (G)
- **G-1** FastAPI gateway normalises message -> Task; allow-list enforced, others dropped+logged.
- **G-2** Telegram adapter; **G-3** CLI adapter; **G-4** Web UI adapter; **G-5** WhatsApp; **G-6** Email.
- **G-7** Reply router sends to origin channel.

### Chat (C)
- **C-1** `/chat` page: persistent chat history (SQLite `chat_message`), survives restart; one input box.
- **C-2** Local model routes each message: `chat` | `search` | `task` (router role, D10). Explicit `/task <text>` and `/search <text>` skip routing.
- **C-3** Normal chat answered by local model with last N messages as context.
- **C-4** Web search: DuckDuckGo (`ddgs`, no key) -> local model answers from results, sources listed. Failure degrades to a plain message.
- **C-5** Task from chat: `/task` creates task (channel `web`) at once; auto-detected task shows a proposal + "Submit as task" button (no cloud spend without confirmation).
- **C-6** Task cards in chat show live status/result from DB and link to the task page.

- **C-7** Sessions: create / list / rename / archive; persisted in SQLite; title auto-set from first message; sidebar lists by last activity. Empty sessions are not created until the first message.
- **C-8** Streaming: assistant replies stream incrementally (NDJSON over POST); Stop cancels and the partial reply is saved.
- **C-9** Idempotent send: every user message carries a `client_id`; a repeated id in the same session never creates a second message or a second reply. UI clears the input immediately and locks send while a reply streams.
- **C-10** Task tools in chat (deterministic, from DB, no LLM guessing): status by id / "latest" / implied last task in session, list tasks, show result. Questions about a task ("why did #2 fail?") are answered by the local model from that task's real data (message, plan, trace, result).
- **C-11** Task-bound chat: each task page has an "Ask about this task" panel = session `task-<id>` with that task as context.
- **C-12** Proactive notices: when a task shown in a chat reaches Done/Failed, one notice message with the result is added to that chat (exactly once).
- **C-13** Safe rendering: all model/user text escaped; markdown-lite (code fences, inline code, bold, lists, http(s) links only).
- **C-14** Pro UX: sidebar, empty-state suggestions, timestamps, copy button, sticky-bottom autoscroll, Enter=send / Shift+Enter=newline, retry on error, responsive + dark mode.

### Model management (M) — Ollama-based manager, hardware fit, per-role models
- **M-1** Provider interface (health, list, show, ps, chat, stream, embed, pull, delete, unload). `OllamaProvider` + `OpenAICompatProvider` (llama.cpp server / LM Studio / vLLM / any custom endpoint; pull/delete unsupported).
- **M-2** Roles: router, chat, search, task_qa, soft_step, summary, embeddings. Each maps to (provider, model). Stored locally in SQLite `setting`; defaults from `.env`. Resolved at CALL time, so changes apply without restart.
- **M-3** Hardware detection (GPU name / VRAM total+free via nvidia-smi, RAM, threads). Missing GPU is handled.
- **M-4** Fit estimator: verdict gpu | partial | cpu | too_big with estimated GPU %, from model size + context + free VRAM/RAM. Loaded models show the MEASURED split from `ollama ps`. Calibrated on observed: gemma4:12b -> ~46% GPU, qwen3:4b -> 100% GPU on a 6 GB card.
- **M-5** Catalog: curated model list (sizes/params/quant resolved live from the Ollama registry manifest, cached) + Hugging Face GGUF search with per-quant file sizes and `hf.co/<repo>:<quant>` pull tags.
- **M-6** Download manager: background pull jobs with progress, cancel, de-dup; Ollama resumes partial pulls. Delete and unload.
- **M-7** Model test: tokens/s, JSON-following, tool-calling (if capable), clean-output (reasoning-leak) check.
- **M-8** Role recommendation per role (non-thinking, fits GPU fully, largest such; embeddings by name).
- **M-9** API `/api/models/*` and UI page Settings -> Models: hardware card, role table, installed, catalog, Hugging Face, downloads, custom endpoints. Deleting a model used by a role needs force.
- **M-10** Custom endpoints (OpenAI-compatible) can be added/removed/tested and assigned to roles. Secrets stay in the local DB and are never returned by the API.

### Direct engine (D) — run GGUF models with llama.cpp, no Ollama (M3)
- **D-1** Provider `local` implements the same interface as `ollama`, so roles, fit, test, delete and unload work unchanged. Always listed; health says whether the runtime is installed.
- **D-2** Runtime installer: newest llama.cpp release with Windows assets (tags are `bNNNN`, all flagged prerelease); variant chosen from hardware (NVIDIA driver CUDA >= 13.4 -> cuda-13.4, >= 12.4 -> cuda-12.4 + cudart, else vulkan; no GPU -> cpu). User can override. Installed into `runtime/llama.cpp/<tag>-<variant>/`.
- **D-3** Trust: downloads only from github.com/ggml-org/llama.cpp release URLs and huggingface.co; SHA-256 verified against the published digest (mismatch = delete + fail); zip extraction guarded against path traversal; nothing is downloaded or run until the user clicks Install and confirms the file list, sizes and source.
- **D-4** Resumable downloader (HTTP Range, `.part` file, atomic rename, cancel) used for runtime zips and GGUF files; emits the same progress events as Ollama pulls so the Downloads panel and JobManager are reused.
- **D-5** Local model library in `models/`: list GGUFs (size, quant), download from Hugging Face (`hf.co/owner/repo:QUANT`, sha256 from the Hub), delete, and Import from Ollama (reuse an Ollama model's GGUF blob: hard link, else copy).
- **D-6** Managed `llama-server`: start/stop/status, free port on 127.0.0.1 only, full GPU offload, context size setting, log file with tail; one model at a time (VRAM); starts on first use by a role; stopped on app exit; only our own child process is ever killed.
- **D-7** API: runtime plan/status/install, server status/start/stop/log, Ollama import; UI tab "Direct (no Ollama)" with runtime card, local models, server card and downloads.
- **D-8** Timings from llama-server are mapped so the model Test button reports real tokens/s.

### UI (U)
- **U-1** Task Board, Task Detail (live trace), Approvals, Skill Library, Lessons, Settings (arch §4).

## 3. Stoppable / resumable / trackable design
- Truth files: `docs/tasks/TASKS.md` (dev tasks), `docs/tasks/PROGRESS.md` (append-only log + NEXT pointer), `CLAUDE.md` (resume protocol).
- Runtime truth: SQLite `task`, `trace_step`, checkpoints. WAL mode; write-before-act, mark-after-act (idempotent steps).
- Tracker CLI `tools/track.py`: `status`, `next`, `done T-xx`, `start T-xx`, `block T-xx "why"` edits TASKS.md + appends PROGRESS.md.

## 4. Test strategy
- pytest; unit (pure), integration (SQLite temp, Ollama mock), live (`-m live`, opt-in, real CLIs/keys).
- Red -> Green -> Refactor per task; each task lists its test file.
- Coverage of state machine + resume is mandatory.
