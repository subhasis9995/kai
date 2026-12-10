# TASKS — Tauri 2 + React UI (P24+).
Same protocol as TASKS.md. Backend stays Python (sidecar). Old UI stays until parity (P28).

## P24 Prerequisites
- [x] P24-01 · Rust stable via rustup (winget Rustlang.Rustup) · rustc 1.98.1, cargo 1.98.1
- [x] P24-02 · MSVC C++ Build Tools 2022 installed (user approved UAC); verified: cargo new + cargo run prints Hello, world!
- [ ] P24-03 · `pnpm tauri info` green (run after scaffold in P26/P28)

## P25 Backend hardening
- [x] P25-01 · schemas.py response contracts + src/tools/gen_types.py -> src/ui/src/api/schema.ts + tests/test_contract.py (live endpoints validated)
- [x] P25-02 · events.py EventBus + EventPump + SSE /api/events (jobs, meter, models, tasks, notification)
- [x] P25-03 · security.py per-run token (KAI_TOKEN) + Origin check + cookie trade; spa.py serves ui/dist at /app with CSP
- [x] P25-04 · library_api.py (skills, lessons, task submit JSON)
## P26 React scaffold
- [x] P26-01 · Vite 8 + React 19 + TS 6 strict + Tailwind 4 + TanStack Router/Query + Zustand + Radix; eslint clean; lazy routes
- [x] P26-02 · api client/hooks/events/chatStream, voice.ts, markdown (sanitised), UI primitives, Shell/Sidebar/CommandPalette
## P27 Screen port
- [x] P27-01 · Today (+chat dock), Chat (sessions, streaming, tier badge, task cards, approvals, mic, speak), Task panel (Log + Files) on the right
- [x] P27-02 · Archive, Search, Memory (+style, share), Usage/Audit/Health, Settings (Profile, General, Voice, Models), Tasks, Skills, Lessons
- [x] P27-03 · Vitest 20 tests + Playwright 14 e2e (msedge, mocked API, fake mic) green; e2e caught + fixed a real recorder re-creation bug
## [x] P28 Tauri shell: tray, single-instance, autostart, notifications, Rust sidecar supervisor, PyInstaller sidecar, NSIS installer  (installer built; live install test left to user)
## [x] P29 Cutover: parity checklist, remove old static/HTML-string pages + pywebview, docs/ADR-005  (old UI removed, 803 pytest green)
