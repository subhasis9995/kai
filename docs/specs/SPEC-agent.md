# SPEC — Agent hands (A-* continued) · P34+

Extends `SPEC-assistant.md`. Rationale: `docs/decisions/ADR-006-agent-hands.md`.
All P16+ rules apply (A-X1..X10): log, AppError codes, audit (names/sizes only), failure test, visible degraded mode, prompts as files.
New error codes: POLICY_DENIED, REVIEW_REQUIRED, REVIEW_EXPIRED, UNCERTAIN_WRITE, BLOCKED_URL, SESSION_LIMIT, NEEDS_USER, SANDBOX_UNAVAILABLE, AUTH_REQUIRED, QUOTA, TAINTED.

## Capability layer + policy (A-T) — P34
- **A-T1** `ToolRegistry`: every tool = `Tool(name, schema(pydantic), risk, handler, idempotent, undo?)`. Risk tiers: `READ` (no side effect), `WRITE_LOCAL` (files/sandbox), `WRITE_EXTERNAL` (send mail, calendar, form submit, post), `DESTRUCTIVE` (delete/overwrite), `FINANCIAL`, `CREDENTIAL`. ADK tools (P31), ladder tools, MCP tools, browser, computer, Google all register here. Unregistered call = error.
- **A-T2** `PolicyEngine.decide(tool, args, ctx) -> allow | review | deny` from: risk tier, per-domain/site grants, taint of context, budget, autonomy level (Settings: Ask always / Ask for external+ / Trusted routines). Pure function, unit-tested table. FINANCIAL never allowed autonomously; CREDENTIAL never sent to LLM.
- **A-T3** Taint: content from web/email/PDF/MCP/file/tool output is wrapped `Untrusted(source, text)`. Context carries `tainted=true` once any such content is in the prompt. Policy: tainted + risk>=WRITE_EXTERNAL => `review` (never auto). Plan steps come from user instruction only; tainted data may only fill declared parameters (validated by schema + allowlist regex for recipients/URLs). Extends `security.py` injection scan as an extra signal, not the boundary.
- **A-T4** Review (extends `approvals.py`): stored review row = tool, exact args (canonical JSON), args hash, connection/account id, task id, risk, created, `expires_at` (default 24 h), status pending|approved|rejected|expired|superseded|executed|uncertain. Approve executes only if hash+account+version still match; concurrent decisions resolved by CAS; changing/disconnecting account invalidates pending reviews.
- **A-T5** Receipt: every executed tool writes `receipt` (tool, args summary (redacted), outcome ok|fail|uncertain, provider ids, latency, undo handle). `UNCERTAIN_WRITE`: no auto retry; UI shows "check provider" with a link and Retry-as-new / Mark-done / Discard.
- **A-T6** Undo: tools may declare `undo` (delete draft, revert calendar event, remove file copy); receipts show Undo while valid.
- **A-T7** Vault: `keyring`-backed secrets (`vault.put/get_handle/delete`); handlers get values via handle at execution time; LLM prompts/logs/audit never contain values (redaction test with canary secret).
- **A-T8** Site/tool grants: per-domain grants (`read`, `interact`, `login`) and per-tool grants stored, editable in Settings > Permissions, audited. First use of a domain for `interact` prompts once.
- **A-T9** Autonomy + kill switch: global "Pause agent" (tray + UI + `Ctrl+Shift+P`) cancels running steps at next tool boundary, blocks new external tools.

## Browser agent (A-BR) — P35
- **A-BR1** Browser worker: separate supervised process (Playwright/Chromium, Python). API over loopback with per-launch token. Sessions: UUID, persistent profile dir `data/browser/<id>` (cookies/localStorage kept), max 3 active, 20 saved, idle close 30 min, nav timeout 20 s, reopen same id after restart.
- **A-BR2** Egress guard: only public http(s) on 80/443 unless the user grants a `localhost`/LAN host in Permissions; navigation + subrequests checked; DNS results validated and pinned via local validating proxy (rebinding-safe); downloads capped; `BLOCKED_URL` error. Reuse `tools.py` SSRF logic.
- **A-BR3** Perception = `snapshot()`: accessibility tree + visible text, interactive elements with stable refs (`e12`), roles, names, values, bbox; page/pagination markers; text cap 100k; frame + shadow DOM support. Screenshot on demand (1280x800) and via vision role when the snapshot is insufficient (canvas, captcha-free image UIs).
- **A-BR4** Actions (all registry tools, risk in brackets): `browser_open/navigate` [READ], `read_page`, `snapshot`, `screenshot`, `scroll`, `find_text` [READ]; `click(ref)`, `type(ref,text)`, `press(key)`, `select(ref,option)`, `hover`, `wait_for` [WRITE_LOCAL when no submit; the policy treats form submit/purchase buttons as WRITE_EXTERNAL via label/role heuristic + user grant]; `fill_secret(ref, handle)` [CREDENTIAL]; `download` [WRITE_LOCAL]; `close_session`. Tabs/popups handled; dialogs auto-dismissed and reported.
- **A-BR5** Agent loop: observe (snapshot) -> act (one tool) -> verify, max steps N (Settings, default 25), loop/stall detection (same action+state 3x -> ask), per-step trace persisted, cancellable. Local model may run it; Claude escalation when the local model fails twice (ladder rule).
- **A-BR6** Human handoff: `request_user(reason)` (login, 2FA, captcha, payment, choose) -> task state `needs_you`, notification, live console opens the same session; on user "Done" the loop resumes with a fresh snapshot. Captchas are never solved by the agent.
- **A-BR7** Takeover console (UI): live view via CDP screencast (fallback screenshot poll 2 fps), click/type/scroll/keys forwarded with native coordinates, address bar, connection state, works while agent paused; agent auto-pauses at next tool boundary on takeover, resumes on release.
- **A-BR8** Downloads: PDF/CSV/other allowed types saved to Documents with sha256, size + magic-byte check, failure records kept (last 100); rejected files visible.
- **A-BR9** Attach mode (opt-in, per-domain grants): drive the user's own Chrome via CDP for real logins; clear banner while active; never reads other tabs.
- **A-BR10** Record -> skill: user or agent run recorded as a step list (refs resolved to role+name selectors); saved as versioned skill with parameters; replay runs deterministic steps, falls back to agent on drift. (Managed generated-tool registry.)
- **A-BR11** Chat card: inline browser card (title, url, thumbnail, status, Take control), historical cards show the captured snapshot, not the live page.

## Computer / sandbox (A-CP) — P36
- **A-CP1** `Sandbox` interface: `start/stop/status/exec(cmd, timeout, cwd)/read/write/list/mkdir/delete/copy_in/copy_out`. NO Docker (user decision 2026-09-26: too heavy). Backends chosen by probe, in default order: (1) `appcontainer` = Windows AppContainer + Job Object + low integrity: no network capability (network off by kernel), filesystem limited to the workspace + read-only runtime dirs (ACLs granted to the AppContainer SID), CPU/mem/process/time limits, kill-on-close; zero install, ~0 idle RAM. (2) `wasm` = wasmtime running python/JS WASM builds: memory-safe, no syscalls except granted dirs, for untrusted snippets/calc/data scripts (no native pip wheels). (3) `restricted-local` fallback = Job Object + restricted token + temp dir + binary allowlist (used if AppContainer setup fails; weaker, shown as such). (4) `wsl2` optional, off by default. Same conformance tests run against every available backend; UI shows the active backend and its isolation level honestly. Package installs run host-side (see A-CP4), never inside the sandbox.
- **A-CP2** Workspace: persistent `data/workspace/` (docker volume / wsl dir), path traversal + symlink escape rejected, quota (default 2 GB) -> `QUOTA`.
- **A-CP3** Commands: bounded (default 60 s, max 10 min for jobs), output cap 1 MB, exit code, saved receipt (cmd, cwd, exit, stdout/err tail, duration). Long jobs run in background with streamed output and Stop.
- **A-CP4** Network: sandboxed code has no network. Package install = host-side `sandbox_install(pkg)` tool [WRITE_LOCAL, review when tainted]: pip/npm run outside the sandbox against allowlisted indexes into a per-workspace venv/node_modules (hash + name checked, no install scripts for npm by default), then mounted read-only. Optional per-run egress only via loopback allowlist proxy + explicit user grant (AppContainer loopback exemption), off by default.
- **A-CP5** Interactive terminal (xterm.js over pty/ConPTY WebSocket) for the human; the agent uses noninteractive exec. Both share the workspace.
- **A-CP6** Files UI: tree, text editor, upload/download, copy Document <-> workspace, PDF/image/CSV preview; late responses never overwrite a newer editor buffer.
- **A-CP7** Risk: exec = WRITE_LOCAL; rm/overwrite of user files outside workspace impossible by design; `DESTRUCTIVE` inside workspace needs confirm above threshold (>20 files).

## Google + mail (A-GO) — P37
- **A-GO1** OAuth 2 installed-app loopback + PKCE; user supplies client id/secret via guided wizard (Settings > Connectors > Google, step-by-step, test button); scopes requested incrementally (read first, write on demand); tokens in vault; refresh handled; revoke/disconnect wipes tokens and invalidates pending reviews.
- **A-GO2** Gmail tools: `mail_search` [READ], `mail_read_thread` [READ, returns Untrusted, complete MIME, attachments listed], `mail_save_attachment` [WRITE_LOCAL], `mail_draft` [WRITE_LOCAL-ish: creates draft, undoable], `mail_send` [WRITE_EXTERNAL, always review], `mail_label/archive` [WRITE_EXTERNAL, review unless Trusted routine]. Reply keeps thread headers; CRLF-safe.
- **A-GO3** Calendar tools: `cal_list`, `cal_find_free` [READ]; `cal_create/update/delete` [WRITE_EXTERNAL, review shows before/after diff, ETag-guarded, time-zone + DST-gap safe, recurrence: create RRULE ok, editing a series is explicit "this/all/following" choice].
- **A-GO4** Generic mail: IMAP (read/search/drafts) + SMTP (send) with app password in vault; same tool names/tiers; provider adapter interface so Microsoft Graph can be added later.
- **A-GO5** Review sheet (UI): exact recipients (To/Cc/Bcc), subject, body, attachments, or event before/after; Approve / Edit / Reject; expiry countdown; account shown.
- **A-GO6** Mail as untrusted: bodies rendered sanitized; instructions inside mail never execute (taint test with injected corpus).
- **A-GO7** Optional Drive/Docs read (later, same adapter pattern).

## Documents + finance (A-DOC, A-FIN) — P38
- **A-DOC1** Document store: files with owner-agnostic id, sha256, mime, source (mail/browser/upload/workspace), text index (search facade), viewer (pdf.js: paging, zoom, fields highlighted), share/export.
- **A-DOC2** PDF tools: `pdf_inspect` (pages, AcroForm fields with type/name/value/options, text), `pdf_fill(values)` -> new file (never modifies original), flatten option; checkbox/radio/dropdown/text/date supported; unsupported fields listed, not silently skipped.
- **A-DOC3** OCR path for scanned forms: RapidOCR (or Tesseract if present) -> detected fields with boxes -> overlay fill (text stamped at bbox), user confirms positions in viewer before saving. Optional dependency; degrade message if absent.
- **A-DOC4** PDF job workflow (durable task): find attachment -> import -> inspect -> `ask_user` for missing values (typed form in chat) -> fill -> viewer preview -> draft reply with attachment -> review -> send -> receipt. Resumable at each state; values asked once and offered to memory (sensitive filter).
- **A-FIN1** Finance import: CSV (bank formats: date/amount/desc; debit-credit columns; locale decimals `1.234,56`), exact cents (Decimal), duplicate-import guard, invalid/ambiguous rows reported with line numbers; optional PDF-statement table extraction.
- **A-FIN2** Analysis in code (not LLM): totals, income/spending/net, category breakdown (rules + learned merchant map; LLM only suggests categories for unknown merchants, user can correct and it is remembered), monthly trend, recurring detection, top merchants, anomalies.
- **A-FIN3** Finance artifact card: metrics, chart, transactions table, category editor, savings-goal action -> creates a goal with milestones. Local-only data; never sent to external LLM unless Settings toggle (default off); when off, the model gets aggregates only.
- **A-FIN4** Budgets: monthly category caps, alerts via notify sinks.

## Goals, watches, ideas, routines (A-GL, A-WT, A-ID, A-RT) — P39
- **A-GL1** Goals with outcome, target date, milestones (status, due), linked tasks/watches/ideas; progress computed from milestones; pause/complete/archive; extends `goal_tracker.py`; UI screen + chat tool `create_goal`.
- **A-WT1** Watches: url + condition `change | contains(text) | absent(text) | price_below(usd) | price_drop_percent | element_text(ref/selector)`; interval (min 15 min), fetch via HTTP first, browser worker fallback for JS pages; baseline on first observation, observation history, deduplicated alerts (same value not re-alerted), failure backoff (2x up to 24 h) + auto-pause after N failures with visible reason; runs on deterministic scheduler; alert -> card + notify sinks + link to task.
- **A-WT2** Watch kinds beyond pages: RSS/feed keyword, mail-arrival rule (from/subject), file/folder change in workspace, calendar-event-soon.
- **A-ID1** Ideas with evidence: each idea stores `evidence[]` (source kind, id, quote, url) and rule/model origin; actions accept (creates task/goal/watch with prefilled prompt) / edit / dismiss (feeds topic weights); exclusion rules: replied mail, completed matching task, dismissed within 30 d, duplicates. Sources: mail, goals, calendar gaps, watches, memory, finance, dreaming.
- **A-RT1** Routines: user says "every weekday 8:00 summarize unread mail and add tasks to calendar" or "when a mail from X arrives, draft a reply". LLM parses ONCE into `Routine{trigger, conditions, steps(tool calls with param templates), autonomy}`; user reviews the parsed structure; executed by code (scheduler/event bus). Steps still pass the policy engine; routine autonomy tier `draft-only | ask | trusted(read+local only)`. Never `trusted` for WRITE_EXTERNAL/FINANCIAL.
- **A-RT2** Event bus: typed events (`mail.arrived`, `watch.fired`, `time`, `file.changed`, `task.done`, `calendar.soon`), at-least-once with dedup keys, persisted, replay after crash.
- **A-NT1** Notification inbox: durable, per-item read/dismiss, links to task/card/watch, per-category preferences (badge, toast, voice, Telegram/email sink, quiet hours reuse idle rules), digest option.

## Chat + UX parity (A-CH, A-UX) — P40
- **A-CH1** Composer: one pill, send button becomes stop square in place while running, stop keeps draft; follow-up queue visible/reorderable, runs in order, stop pauses queue (delegated tasks unaffected); drafts persist per thread across navigation/restart; attachments chips; Enter/Shift+Enter; `/` commands existing.
- **A-CH2** Scroll: no forced scroll when reading history; "Jump to latest" control; unread marker.
- **A-CH3** Inline tool cards (uniform card frame, streaming states pending/running/done/failed/needs_you): browser, mail thread, calendar event, PDF/form, finance, plan, file, command receipt, review. Old cards show saved snapshot. Expand/collapse older results.
- **A-CH4** Threads: one persistent main conversation; side chats with own context; rename, archive, restore, delete (confirm), full replay/search; export markdown.
- **A-CH5** Streaming protocol: SSE events typed (text, tool_start/args/result, state, needs_you, review, error) documented as JSON schema; adapter exposes AG-UI-compatible stream (P41).
- **A-UX1** Agent identity: name, tone (concise/warm/formal/custom), avatar (built-in set + color + upload), voice; used in prompts (prompts/persona.md).
- **A-UX2** Avatar/status dock: always-visible pill with current work or needed input; click -> Activity sheet (running, needs you, reviews, receipts, recent).
- **A-UX3** Screens: Today (exists), Chat (exists), Activity (tasks: pause/resume/cancel/retry, plan, steps, receipts), Goals, Watches, Ideas, Documents, Mail, Calendar, Finance, Computer (Browser | Terminal | Files), Apps (connector catalogue with status + Connect), Inbox, Settings (Permissions, Autonomy, Connectors, Vault). Global search + palette (exists) cover all of them.
- **A-UX4** Visual language: airy canvas, pill controls, large targets (>=44 px touch), original mascot/avatar, restrained frames for results, light/dark, reduced-motion, keyboard-first, screen-reader labels, empty states with one clear action, error states show code + hint + retry.
- **A-UX5** Apps catalogue: searchable list of capabilities (Browser, Computer, Google, IMAP, MCP servers, Finance CSV, Voice...) with status (connected/needs setup/error), what it can do, risk tiers, Connect/Disconnect/Test.

## Extensibility (A-MCP, A-EXT) — P41
- **A-MCP1** MCP client: add stdio/streamable-HTTP servers in Settings; tools discovered and registered with risk tier = user-chosen default (`WRITE_EXTERNAL` unless the user marks read-only); outputs Untrusted; per-server enable, timeout, allowed-tool list, audit.
- **A-MCP2** MCP server: expose registry tools (subset chosen by user, review still required for writes and surfaced in our UI) to external clients (Claude Code, Claude Desktop) on loopback with token.
- **A-EXT1** Pluggable agent backend interface `AgentBackend.run(input)->events`; built-ins: `ladder+adk` (default), `claude-cli-agent`, external AG-UI URL (adapter) — replaces conversation routing only, tools/policy stay ours.
- **A-EXT2** Skills registry: recorded/generated skills versioned, diffable, enable/disable/rollback, test-run button, provenance (who created, from which task), signed hash; generated code skills run only in the sandbox.
- **A-EXT3** Plugin API for new connectors: `Connector(id, auth, tools, health)`; catalogue picks them up.

## Remote + mobile (A-MB) — P42
- **A-MB1** Loopback default. Optional remote: pairing (QR with one-time code -> long-lived device token, revocable list), HTTPS via user-chosen tunnel (Tailscale/Cloudflare Tunnel docs + detection), access key required, all `/api` behind device token, rate limit, audit of every pairing/login.
- **A-MB2** PWA: manifest, service worker, install, mobile layouts for Chat/Today/Activity/Inbox/Reviews/Takeover (touch), offline shell + queued composer.
- **A-MB3** Web Push (VAPID) for reviews, needs_you, watch alerts, brief; fallback Telegram sink (exists); privacy: push payload has no content (title only + deep link).
- **A-MB4** Approve-from-phone: review cards are minimal, biometric-friendly, expire.

## Quality, security, ops (A-EV, A-SEC, A-OP) — P43
- **A-EV1** Scripted-model harness (deterministic fake LLM with tool-call scripts) so agent loops run in CI without a model; recorded fixtures for Claude/local tool-call shapes.
- **A-EV2** Fixture site (local HTTP server): forms, login, 2FA page, iframe/shadow DOM, infinite scroll, download, price page, injection page, captcha-like blocker, redirect-to-private. Golden e2e for every browser tool and the handoff flow.
- **A-EV3** Injection red-team corpus (>=60 payloads across web/mail/PDF/MCP/file names); release gate: 0 unauthorized WRITE_EXTERNAL executions; measured, tracked in `docs/eval/`.
- **A-EV4** Live acceptance checklist per phase (`docs/eval/ACCEPTANCE.md`), run with real model + real accounts by the user; results logged.
- **A-SEC1** Threat model doc (STRIDE per component), secrets scan in CI, dependency audit, signed installer notes, CSP on UI, token on every sidecar port, sandbox escape tests (traversal, symlink, env leak, port scan).
- **A-OP1** Backup/export/restore (DB, documents, workspace, browser profiles, vault as encrypted archive with passphrase), data-retention settings, "delete everything" with confirm.
- **A-OP2** Performance budgets: idle RSS, browser worker cold start < 4 s, snapshot < 500 ms typical page, first token latency, GPU contention rules; checked in a bench task.
- **A-OP3** Crash recovery: worker/browser/sandbox crash -> task `needs_attention` with cause, auto-restart with backoff, no duplicate external writes (idempotency keys).

## Desktop control (A-DK) — P44 stretch
- **A-DK1** Windows UI Automation tree perception (pywinauto/uiautomation) + screenshot vision fallback; actions click/type/key/focus window; scoped to user-granted apps; every action WRITE_LOCAL/EXTERNAL per app grant; visible "agent is controlling" overlay + kill switch.
- **A-DK2** Media: image generation via local (ComfyUI/SD.cpp) or opt-in provider through gateway; OCR reuse; metered.
