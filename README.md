# Kai (local AI company + personal assistant)

All runtime state is local and lives in the hidden `.kai/` folder (SQLite `.kai/data/kai.db`, `.kai/lessons/`, `.kai/models/`, `.kai/workspace/`, `.kai/inbox/`, `.kai/documents/`); app files stay at the root: `skills/`, `src/ai/prompts/`, `docs/`. Secrets only in `.env`.

## Use it
Fresh clone? Run `setup.cmd` (or `src/tools/setup.sh`): it checks what is missing, asks per step, and installs uv, Node, Ollama and models, builds the UI, creates `.env` and the `/build` folder. Add `--dry-run` to only see the plan. Guide: `docs/guides/setup.md`.
```
.venv\Scripts\python -m kai serve        # headless server + worker; the UI refuses plain browsers (KAI_ALLOW_BROWSER=1 for dev/e2e only)
.venv\Scripts\python -m kai autostart on # start with Windows (or Settings > General > Start with Windows)
launch-desktop.bat                         # starts Ollama if down and opens the Kai desktop app (it runs its own server)
cd src-tauri && cargo tauri dev            # native desktop window (needs Rust + tauri CLI; build ui first: cd ui && pnpm build)
```
First run: open **Settings > Profile** (name, city, English/Bengali, briefing time). The morning brief (news for your city,
India politics/business/tech, AI research) is built at that time, or at login if the PC was off; **Refresh brief** on Today.

Answers: local model first, then web search with sources, then Claude (subscription CLI) only when needed and within
the token budget you set in **Usage**. Voice: press the mic in chat (download the speech model once, ~470 MB).

## Develop
```
.venv\Scripts\python -m pytest                 # unit tests (offline, TDD)
.venv\Scripts\python -m pytest -m live         # real CLIs / Ollama / keys
.venv\Scripts\python -m kai doctor       # connectivity probes
.venv\Scripts\python -m kai submit "msg" # queue a task
.venv\Scripts\python -m kai work         # worker: resumes interrupted tasks, runs queued
```
Resume protocol: `CLAUDE.md`. Docs index: `docs/README.md`; architecture `docs/ARCHITECTURE.md`; plan and state `docs/tasks/PROGRESS.md`.
Logs (JSON, rotating): `data/logs/`. Audit trail + usage: Usage page (`/ui/system`).

## Design principles: local-first and sovereign

Kai runs entirely on the user's workstation, with no mandatory cloud telemetry, Docker dependency or third-party credential vault.

| Capability | How Kai does it |
|---|---|
| **Host Sandbox** | Native Windows AppContainer + Job Objects (no Docker required, kernel-enforced zero-network workspace) |
| **Browser Agent** | Persistent local Edge/Chromium profiles, live screencast CDP attach (`A-BR9`), egress guard with DNS-pinning |
| **Safety & Policy** | Deterministic Taint Tracking (`A-T1..T4`), 4 autonomy tiers, CAS optimistic-concurrency reviews for all external writes |
| **Prompt Injection** | Untrusted input wrapping + Taint Tracker release gate (0 unauthorized external writes across 65 adversarial vectors) |
| **Extensibility** | Standard MCP Client & Loopback Server (`/api/mcp`), AG-UI SSE stream adapter, versioned Skills Registry with diff & rollback |
| **Data & Backup** | Sovereign encrypted archives (`A-OP1`, PBKDF2HMAC + Fernet), configurable retention, one-click sovereign reset |
| **Resource Footprint**| 25.6 MB idle RSS, < 700 ms cold start, single-resident GPU VRAM policy (no VRAM contention) |

