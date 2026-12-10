# Setup track (PSU-01+) - one command from clone to working Kai

Guide: `docs/guides/setup.md`. Code: `src/backend/kai/setup.py`, `src/tools/setup.ps1|setup.sh|setup_kai.py`, `setup.cmd`. Tests: `tests/test_setup.py`.

- [x] PSU-01 (2026-12-02) Step detection with fake `which` / filesystem: git, uv, venv, node, pnpm, ui install and build, claude, ollama, models, gemini, BMAD readiness, `.env`, build folder, doctor.
- [x] PSU-02 (2026-12-02) Confirmation plan: numbered list, y/n per step, `--yes`, `--dry-run`, dependency and offline skips, per-step failure isolation, summary and next command.
- [x] PSU-03 (2026-12-02) `.env` from `.env.example` without overwrite, hidden optional keys; `delegate.roots` registered through `Store`.
- [x] PSU-04 (2026-12-02) Wrappers (`setup.cmd`, `src/tools/setup.ps1`, `src/tools/setup.sh`) and the self-check (`python -m kai.setup doctor`, no model calls).
- [ ] PSU-05 Live run on a clean Windows VM / second machine (installs real software; needs the user).
