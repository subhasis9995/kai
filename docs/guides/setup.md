# Setup on a fresh machine

```
setup.cmd --dry-run        # Windows: print what would happen, change nothing
setup.cmd                  # ask y/n for every missing step, then run the confirmed ones
setup.cmd --yes            # accept every step (no questions)
scripts/setup.sh           # macOS / Linux, same flags
```
Extra flags: `--dev` (`uv sync --extra dev`, pytest/ruff), `--models big` (also pull `qwen3:8b`, ~5 GB; set `LOCAL_MODEL` in `.env` to use it).

Logic: `src/kai/setup.py` (stdlib only, so it runs before dependencies exist), tests `tests/test_setup.py`. The wrappers find `uv` or Python 3.11+ to run it; with neither, `setup.ps1` offers `winget install astral-sh.uv`.

## What it does
It first detects what is present, prints a numbered list, asks once per missing step, then runs the confirmed ones. Every command is printed before it runs. A failed step never stops the others; the summary lists done / present / skipped / failed and the command to start Kai. Re-running is safe: present things are skipped, `.env` and `.kai/` are never overwritten, nothing is deleted.

| Step | Detect | Action |
|---|---|---|
| Git, uv, Node LTS, Ollama | on PATH | winget (Windows), brew (macOS), apt or the official script (Linux, shown first) |
| Python env | `.venv` imports Kai | `uv sync` |
| pnpm, UI packages, UI build | `pnpm`, `ui/node_modules`, `ui/dist/index.html` | `npm i -g pnpm`, `pnpm install --frozen-lockfile`, `pnpm build` |
| Claude Code CLI | `claude` (or `CLAUDE_BIN`) | `npm i -g @anthropic-ai/claude-code`; then YOU log in (`claude`, `/login`) |
| Local models | `ollama list` | `ollama pull` of `LOCAL_MODEL` (`qwen3:4b-instruct` ~2.5 GB) and `EMBED_MODEL` (`nomic-embed-text` ~0.3 GB) |
| Gemini CLI | `gemini` | detect only (optional H2 tier): `npm i -g @google/gemini-cli` |
| BMAD readiness | check only | `npx`, `git`, `uv` present and `bmad-method` reachable on npm. Kai installs BMAD into each project on its first `/build`; global BMAD skills are only reported |
| `.env` | file exists | copy of `.env.example` (machine-specific path dropped); optional keys asked with hidden input, blank skips |
| Build folder | `delegate.roots` empty | creates `.kai/projects` and registers it through Kai's Store; without it `/build` refuses to start |
| Self-check | always | `python -m kai.setup doctor`: tools, store opens, build folders, Ollama and models (no model calls, no cost) |

## Notes
- Nothing runs elevated silently. If winget or sudo needs admin, the step fails with a hint; re-run from an elevated shell.
- No network: steps that download are skipped with a message; re-run when online.
- A tool installed in this run may not be on PATH until a new terminal is opened (Windows PATH is re-read where possible).
- Start Kai afterwards: `.venv\Scripts\python -m kai serve`, then http://127.0.0.1:8787/app (or `tools\kai.cmd`).
