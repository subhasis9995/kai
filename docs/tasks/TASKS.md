# Kai — Tasks

Marks: `[ ]` todo · `[~]` in progress · `[x]` done (tests green) · `[!]` blocked.
Format: `- [ ] ID · title · deps: … · spec: … · test: …`
Rule: write test first (red), then code (green). Update via `python src/tools/track.py`.

## P0 Foundation (env + connectivity + tracking)
- [x] P0-01 · Scaffold: uv venv `.venv`, pyproject, package skeleton, pytest config · deps: – · spec: E-1 · test: tests/test_smoke.py
- [x] P0-02 · Tracker CLI `src/tools/track.py` (status/next/start/done/block) · deps: P0-01 · spec: §3 · test: tests/test_track.py
- [x] P0-03 · Config loader (.env, required/optional) · deps: P0-01 · spec: E-2, NFR-4 · test: tests/test_config.py
- [x] P0-04 · Probe framework + `doctor` CLI + mock mode · deps: P0-03 · spec: E-1, E-7 · test: tests/test_doctor.py
- [x] P0-05 · Claude CLI probe (headless) · deps: P0-04 · spec: E-3 · test: tests/test_probe_claude.py (+live)
- [x] P0-06 · Gemini CLI probe (Windows shim) · deps: P0-04 · spec: E-4 · test: tests/test_probe_gemini.py (+live)
- [x] P0-07 · Ollama probe (chat + embed); pull models · deps: P0-04 · spec: E-5 · test: tests/test_probe_ollama.py (+live)
- [x] P0-08 · Google API key probe (skip if empty) · deps: P0-04 · spec: E-6 · test: tests/test_probe_google.py (+live)
- [x] P0-09 · Secret-leak test (repo + logs) · deps: P0-03 · spec: NFR-4 · test: tests/test_no_secrets.py

## P1 Spike — ADK + local model  (arch P1)
- [x] P1-01 · Install google-adk, litellm; Manager agent with 2 dummy tools · deps: P0-07 · spec: A-1 · test: tests/test_manager_spike.py
- [x] P1-02 · Benchmark 10 sample tasks on qwen3:14b vs gemma3:12b; record in docs/decisions/ · deps: P1-01 · spec: A-4
- [x] P1-03 · Decide Manager model (local vs Claude fallback) -> ADR · deps: P1-02

## P2 Task core + resume  (T-*)
- [x] P2-01 · SQLite schema + migrations (task, trace_step, feedback, skill, lesson, approval) · spec: T-1 · test: tests/test_db.py
- [x] P2-02 · State machine + transition matrix · deps: P2-01 · spec: T-2 · test: tests/test_state_machine.py
- [x] P2-03 · Trace recorder · deps: P2-01 · spec: T-3
- [x] P2-04 · Checkpoint + `resume()`; kill-mid-task test · deps: P2-02,P2-03 · spec: T-4, NFR-2
- [x] P2-05 · Token/cost accounting + budget guard · deps: P2-01 · spec: T-5

## P3 Skills  (arch P2)
- [x] P3-01 · Skill file format + meta.json parser · spec: S-1
- [x] P3-02 · sqlite-vec index + `list_skills` (active only) · deps: P3-01,P0-07 · spec: S-2
- [x] P3-03 · `load_skill` + lessons join · deps: P3-01 · spec: S-3
- [x] P3-04 · 3 hand-written seed skills · deps: P3-03

## P4 Coder  (arch P3)
- [x] P4-01 · Coder tool wrapping claude/gemini headless · deps: P0-05,P0-06 · spec: A-2
- [x] P4-02 · Git branch per Task, guardrails (no force-push, approval for delete) · deps: P4-01 · spec: A-2

## P5 Gateway + Telegram  (arch P4)
- [x] P5-01 · FastAPI gateway + allow-list · deps: P2-02 · spec: G-1
- [x] P5-02 · CLI adapter · spec: G-3
- [x] P5-03 · Telegram adapter + reply router · deps: P5-01 · spec: G-2, G-7

## P6 Web UI  (arch P5)
- [x] P6-01 · Task Board + Task Detail live trace (HTMX) · deps: P5-01 · spec: U-1
- [x] P6-02 · Approvals, Skill Library, Lessons, Settings · deps: P6-01

## P7 Learning  (arch P6)
- [x] P7-01 · Reviewer agent + bounded fix loop · deps: P4-02 · spec: A-3
- [x] P7-02 · Reflector: lessons + draft skills · deps: P7-01,P3-03 · spec: S-4
- [x] P7-03 · Sandbox test + approval flow + version diff · deps: P7-02,P6-02 · spec: S-5
- [x] P7-04 · Retire rules + injection scan for imports · spec: S-6, S-7

## P8 More channels + hardening  (arch P7, P8)
- [x] P8-01 · WhatsApp adapter · spec: G-5
- [x] P8-02 · Email adapter + `inbox/docs/` ingest · spec: G-6
- [x] P8-03 · Budgets, resume-after-restart soak test, benchmark suite

## P9 Integration (added after P0-P8)
- [x] P9-01 · Scratch workspace (`workspace/`, own git repo) as coder target · deps: P4-02 · test: tests/test_workspace.py
- [x] P9-02 · End-to-end live run: submit -> gemma4 plan -> Claude Code (sonnet-5 low) -> review -> reply, on Task Board · deps: P9-01,P7-02 · test: tests/test_e2e_live.py (live)
- [x] P9-03 · Route plan step through ADK Manager tools (list_skills/load_skill) · deps: P9-02 · spec: A-1 · test: tests/test_manager_plan.py
- [!] P9-04 · GOOGLE_API_KEY + Gemini CLI live · blocked: user must paste key
- [!] P9-05 · Telegram/WhatsApp/email live credentials · blocked: user must supply tokens

## P10 Claude-heavy / local-router redesign (D10, D11) — supersedes plan/review/reflect wiring
- [x] P10-01 · Claude client (`claude -p`, sonnet-5 low, JSON out, token accounting) as `llm(kind,prompt)` · spec: A-5 · test: tests/test_claude_llm.py
- [x] P10-02 · Planner: Claude returns weighted steps JSON; retry; fallback all-heavy · deps: P10-01 · spec: A-5 · test: tests/test_planner.py
- [x] P10-03 · Dispatcher: route heavy->coder, soft->local; trace route · deps: P10-02 · spec: A-6 · test: tests/test_dispatch.py
- [x] P10-04 · Reviewer=Claude with evidence (git diff + test output) · deps: P10-01 · spec: A-7 · test: tests/test_review_evidence.py
- [x] P10-05 · Reflector via Claude · deps: P10-01 · spec: A-8
- [x] P10-06 · Wire orchestrator + __main__; local model = router only; write ADR-002 · deps: P10-03,P10-04,P10-05
- [x] P10-07 · Live e2e re-run of hello task; verify routes + fast finish · deps: P10-06

## P11 Chat interface (C-1..C-6)
- [x] P11-01 · chat_message table + search wrapper (ddgs) · spec: C-1, C-4 · test: tests/test_search.py, tests/test_store.py
- [x] P11-02 · ChatEngine: routing, chat, search, /task, proposal+confirm · deps: P11-01 · spec: C-2..C-5 · test: tests/test_chat.py
- [x] P11-03 · /chat UI (history, send, confirm, live task cards) + nav · deps: P11-02 · spec: C-1, C-6 · test: tests/test_ui.py
- [x] P11-04 · Wire into serve; live smoke in browser · deps: P11-03

## P12 Professional chat (C-7..C-14) — supersedes P11-03 form UI
- [x] P12-01 · Store: chat_session, client_id idempotency, migration · spec: C-7, C-9 · test: tests/test_chat_store.py
- [x] P12-02 · Streaming LLM (`OllamaLLM.stream`) · spec: C-8 · test: tests/test_runtime.py
- [x] P12-03 · Engine: streaming events, idempotent replay, partial save · deps: P12-01,P12-02 · spec: C-8, C-9 · test: tests/test_chat_engine.py
- [x] P12-04 · Task tools: status/list/result/QA + notices · deps: P12-03 · spec: C-10, C-12 · test: tests/test_chat_tasks.py
- [x] P12-05 · Chat API (sessions CRUD, messages, NDJSON stream, confirm, task-session) · deps: P12-04 · spec: C-7..C-11 · test: tests/test_chat_api.py
- [x] P12-06 · Markdown-lite renderer (safe) + node XSS test · spec: C-13 · test: tests/test_md_js.py
- [x] P12-07 · Frontend app (sidebar, streaming, optimistic send, stop, retry, live cards) + task-page panel · deps: P12-05,P12-06 · spec: C-8, C-9, C-11, C-14 · test: tests/test_chat_ui.py + browser verification
- [x] P12-08 · Live verification in browser: no duplicates, input clears, streaming, sessions persist, task from chat, status query

## P13 Model management (M-1..M-10) — M1 + M2 of the model plan
- [x] P13-01 · Providers: OllamaProvider + OpenAICompatProvider · spec: M-1, M-10 · test: tests/test_providers.py
- [x] P13-02 · Settings table + ModelConfig (roles, endpoints) + RoleLLM + wiring · deps: P13-01 · spec: M-2 · test: tests/test_model_config.py
- [x] P13-03 · Hardware detect + fit estimator · spec: M-3, M-4 · test: tests/test_fit.py
- [x] P13-04 · Catalog (curated + registry manifest sizes) + Hugging Face search/files · deps: P13-03 · spec: M-5 · test: tests/test_catalog.py
- [x] P13-05 · Download job manager · deps: P13-01 · spec: M-6 · test: tests/test_downloads.py
- [x] P13-06 · Model test/bench + role recommendation · deps: P13-01,P13-03 · spec: M-7, M-8 · test: tests/test_model_test.py
- [x] P13-07 · Models API · deps: P13-02..06 · spec: M-9, M-10 · test: tests/test_models_api.py
- [x] P13-08 · Settings -> Models UI (+ static tests) · deps: P13-07 · spec: M-9 · test: tests/test_models_ui.py
- [x] P13-09 · Live verification: pull tiny model in UI, assign role, test, unload, delete; real hardware/fit badges

## P14 Output folders, chat-only approvals, output viewer
- [x] P14-01 · Output-root setting + per-task workspace + folder picker API/UI · test: tests/test_output_api.py
- [x] P14-02 · Chat asks where to store output (ask_location card) · test: tests/test_output_api.py, tests/test_chat*.py
- [x] P14-03 · Approvals in chat only (task card, banner, detail page); /ui/approvals tab removed · test: tests/test_output_api.py, tests/test_ui.py
- [x] P14-04 · Task file API (git-branch reads, path safety, sandboxed raw) · test: tests/test_output_api.py
- [x] P14-05 · Viewer panel (tree, tabs, md/code/html/image) + md.js headings/CRLF · test: tests/test_output_api.py, tests/test_md_js.py + browser check

## P15 Direct engine: llama.cpp, no Ollama (D-1..D-8) — M3 of the model plan
- [x] P15-01 · Hardware CUDA version + variant picker + release finder + install plan · spec: D-2 · test: tests/test_llamacpp_runtime.py
- [x] P15-02 · Resumable verified downloader + safe zip extract + RuntimeInstaller · spec: D-3, D-4 · test: tests/test_downloader.py, tests/test_llamacpp_runtime.py
- [x] P15-03 · Local model library: list / HF download (sha256) / delete / Import from Ollama · spec: D-5 · test: tests/test_local_models.py
- [x] P15-04 · llama-server manager (start/stop/ready/log/ensure) · spec: D-6 · test: tests/test_llama_server.py
- [x] P15-05 · LocalProvider + ModelConfig/JobManager wiring · deps: P15-02..04 · spec: D-1, D-8 · test: tests/test_local_provider.py
- [x] P15-06 · API: runtime plan/status/install, server, import · deps: P15-05 · spec: D-7 · test: tests/test_local_api.py
- [x] P15-07 · UI tab "Direct (no Ollama)" · deps: P15-06 · spec: D-7 · test: tests/test_models_ui.py
- [x] P15-08 · Live: install runtime (needs user OK), import Ollama model, start server, chat through a role
- [x] P-STATE-01 · Runtime state in one hidden folder: `paths.state_dir()` = `<repo>/.kai` in a source checkout (flat in KAI_HOME / packaged app), `Config.state`, `migrate_legacy()` moves data/documents/workspace/inbox/lessons/models/runtime into it, `.kai/` in .gitignore · deps: none · test: tests/test_state_dir.py
