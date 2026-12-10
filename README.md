# Kai (local AI company + personal assistant)

All runtime state is local and lives in the hidden `.kai/` folder (SQLite `.kai/data/kai.db`, `.kai/lessons/`, `.kai/models/`, `.kai/workspace/`, `.kai/inbox/`, `.kai/documents/`); app files stay at the root: `skills/`, `src/ai/prompts/`, `docs/`. Secrets only in `.env`.

## Setup & Build

### Prerequisites
- **Python 3.11+** (or [`uv`](https://docs.astral.sh/uv/))
- **Node.js (LTS)** and **pnpm** (`npm install -g pnpm`)
- **Ollama** (for local inference and embeddings)
- **Rust + Cargo** (optional, only needed to build the native Tauri desktop shell in `src/desktop/`)

### Option A: Automated setup
Fresh clone? Run `setup.cmd` (Windows) or `src/tools/setup.sh` (macOS/Linux). It checks what is missing, prompts per step, installs `uv`, Node, `pnpm`, Ollama and models, creates `.venv`, builds the UI, and creates `.env` and `.kai/projects`.
```powershell
setup.cmd --dry-run   # preview the plan without making changes
setup.cmd             # interactive setup (add --yes to accept all, --dev for test/build tools)
```
See `docs/guides/setup.md` for full details.

### Option B: Manual setup & build

1. **Create the Python virtual environment and install dependencies**

   Using `uv` (recommended, uses `uv.lock`):
   ```powershell
   uv sync                # runtime dependencies -> .venv/
   uv sync --extra dev    # include pytest, ruff, pyinstaller, reportlab
   ```
   Or using standard `venv` + `pip`:
   ```powershell
   python -m venv .venv
   .venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
   pip install -e ".[dev]"         # or `pip install -e .` for runtime only
   ```

2. **Configure environment and pull local models**
   ```powershell
   copy .env.example .env          # macOS/Linux: cp .env.example .env
   ollama pull qwen3:4b-instruct
   ollama pull nomic-embed-text
   ```

3. **Install Node dependencies and build the UI**
   ```powershell
   cd src/ui
   pnpm install --frozen-lockfile
   pnpm build                      # outputs src/ui/dist/
   ```
   For frontend hot-reload during development, run `pnpm dev` in `src/ui/`.

4. **Build the native desktop app (optional)**

   Requires `src/ui/dist/` (step 3), the `dev` Python extra (`pyinstaller`), and Rust:
   ```powershell
   # 1. Bundle the Python backend -> build/server/kai-server/kai-server.exe
   .venv\Scripts\python src/tools/build_server.py

   # 2. Build the Tauri desktop executable or NSIS installer
   cd src/desktop
   cargo build --release                      # -> src/desktop/target/release/kai.exe
   ..\ui\node_modules\.bin\tauri.cmd build    # -> src/desktop/target/release/bundle/nsis/Kai_0.1.0_x64-setup.exe
   ```

## Use it

### Option 1: Windows Installer (Recommended for end users)
1. Download `Kai_*_x64-setup.exe` from **GitHub Releases** (or build it locally at `src/desktop/target/release/bundle/nsis/Kai_0.1.0_x64-setup.exe`).
2. Double-click the installer (installs to `%LOCALAPPDATA%\Kai\`, no admin required; if Windows SmartScreen prompts, click **More info → Run anyway**).
3. Launch **Kai** from the Start Menu or `%LOCALAPPDATA%\Kai\kai.exe`.
   - Kai starts even without Ollama installed (you can use cloud API keys/CLIs in Settings, or install Ollama later for local models).
   - Closing the window minimizes Kai to the system tray; right-click the tray icon → **Quit** to exit completely.
   - To uninstall, use Windows **Settings → Apps → Installed apps** or run `%LOCALAPPDATA%\Kai\uninstall.exe`.

### Option 2: From Source (`launch-desktop.bat` / CLI)
```powershell
launch-desktop.bat                         # starts Ollama if down and opens the built desktop app (kai.exe)
cd src/desktop && ..\ui\node_modules\.bin\tauri.cmd dev  # native desktop window in dev mode (build ui first: cd src/ui && pnpm build)
.venv\Scripts\python -m kai serve        # headless server + worker; the UI refuses plain browsers (KAI_ALLOW_BROWSER=1 for dev/e2e only)
.venv\Scripts\python -m kai autostart on # start with Windows (or Settings > General > Start with Windows)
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

