# TASKS - Simple Settings (PSET)

Goal: Settings from 17 sections to 6 + "More"; tile-based; internals behind Advanced; Usage/audit live in Activity.

| ID | Task | Status |
|---|---|---|
| PSET-01 | Usage + Audit + Health + Capabilities become the Activity > Usage tab; `/usage`, `/settings/usage` redirect; sidebar token meter links there | [x] |
| PSET-02 | AI models: 3 mode tiles, Gemini add-on switch, one local model (`PUT /api/models/default-local`, setting `models.default_local`), Advanced fold for per-job/installed/direct/API | [x] |
| PSET-03 | Voice: natural voices + speech-to-text tiles; computer voices folded | [x] |
| PSET-04 | Brain & memory: one page, tabs Overview / Memories / Learned / Skills | [x] |
| PSET-05 | Connections: Google + mailboxes + MCP in one page; legacy single-IMAP card removed | [x] |
| PSET-06 | You: Profile + Assistant + Look & start + Notifications (3 switches, per-type under a fold). Removed "Reading files in chat" and Answer layout; layout automatic (`effective_view_mode`: rules when Claude only) | [x] |
| PSET-07 | Rail: You, AI models, Voice, Brain & memory, Connections, Permissions; More: Study, Claude Code, Backups. Old `/settings/*` URLs redirect | [x] |
| PSET-08 | Live acceptance by the user (walk each page, switch modes) | [ ] |

Notes
- Reverses PE-11 (Settings absorbed Usage). Updated `SPEC-experience.md`.
- Spend caps for Study and Claude Code stay separate budgets (unchanged).
- Settings that bypass the mode (`browser.agent_tier`, `build.model`, `study.default_engine`, `delegate.*`) are untouched; unify later.
- "Share memory with Claude" stays inside Memories (not Overview).
