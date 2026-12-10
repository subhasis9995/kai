# ADR-006 Agent "hands": browser, computer, Google, documents, automation (2026-09-26)

Status: accepted. Trigger: review of what a personal agent with hands needs. Specs: `docs/specs/SPEC-agent.md`. Tasks: `docs/tasks/TASKS-agent.md` (P34-P44).

## Context
A server-hosted personal agent typically offers: persistent Chromium + takeover, a Docker Linux computer, Gmail/Calendar, PDF form jobs, finance CSV, goals/watches/ideas, reviewed actions, durable tasks and rich threads. Common weak points: needs a cloud key, cloud models only, screenshot/text-only browsing, no terminal network, no voice, no learned memory, no cost metering, no routines, no MCP, single owner.
We are a local-first desktop app (Windows, 6 GB GPU, Claude CLI + local models). Our edge already built: local models, ladder, memory, dreaming, voice en+bn, usage ledger, resource manager, installer.

## Principles (system-design stance)
1. **One capability layer.** Every side effect (browser click, shell command, file write, send mail, calendar change, MCP call) is a typed `Tool` in one registry with a risk tier, schema, idempotency key, audit + receipt. No agent code touches a provider directly (extends A-X5).
2. **Policy, not prompts, is the safety boundary.** A deterministic policy engine decides allow / review / deny from (risk tier, domain grant, taint, budget). The LLM never grants itself permission.
3. **Taint tracking (CaMeL-lite).** Anything from web/email/PDF/MCP/file is `untrusted`. A run whose context contains untrusted data cannot call a WRITE-or-higher tool without a human review whose card shows the exact action. Plans are derived from the user's instruction only; untrusted data may fill parameters, never add steps. This is stronger than a prompt-only "treat as data" rule.
4. **Structure over pixels.** Browser agent perceives an accessibility/DOM snapshot with stable element refs (set-of-marks). Screenshots are a fallback (vision role) and for the human. Cheap for small local models; deterministic replays.
5. **Human is a first-class actor.** `needs_you` handoff (login, 2FA, captcha, payment, ambiguous choice) pauses the task, shows the live browser, resumes on the same session. Takeover = same primitive.
6. **Durable + honest.** Event-sourced task log, checkpoints, lease recovery (we have). Add `UNCERTAIN` outcome for external writes: never auto-retry, show provider state, user decides. Receipts for every action; undo where the provider allows (draft delete, event revert).
7. **Sandbox is an interface.** `Sandbox` with backends: Docker (if present), WSL2, restricted-local (Job Object, temp workspace, allowlisted binaries, no network). Windows users without Docker still get a computer. Network egress optional through an allowlist proxy.
8. **Extensible by standard.** MCP client (any MCP server becomes tools, all under the same policy) and MCP server (Kai tools usable by Claude Code etc.). Skills can be recorded from a browser workflow and versioned ("managed generated-tool registry").
9. **Proactive, deterministic triggers.** Event bus (mail arrived, watch fired, time, file changed) -> routines (user-defined "when X do Y", parsed once by LLM into a structured rule, executed by code). Extends A-X8.
10. **Own the eval loop.** Scripted-model harness + local fixture site + injection corpus in CI. Every tool has a fixture test and a red-team test. Agents without evals regress silently.
11. **Local first, remote optional.** Server binds loopback. Phone access = PWA over opt-in tunnel with pairing + access key + Web Push. No mandatory cloud.
12. **Portability.** Export/backup/restore of DB, docs, profiles, vault (encrypted). No lock-in.

## Decisions
- D-A1 Browser = Playwright (Python) in a separate worker process supervised by launcher; profile per session under `data/browser/`; CDP screencast for takeover; optional attach to user's own Chrome via CDP (explicit opt-in, per-domain grants) because desktop-local can use real logins.
- D-A2 Secrets: `keyring` (Windows Credential Manager/DPAPI); vault API returns handles, not values; browser `fill_secret(ref, handle)` types without the LLM seeing the value.
- D-A3 Google: OAuth installed-app loopback + PKCE, user-supplied client id (documented 10-step guide), tokens in vault. Plus generic IMAP/SMTP (app password) path because Google verification for restricted Gmail scopes is heavy for personal use.
- D-A4 Documents: pypdf/pdfplumber for AcroForm; OCR optional (RapidOCR/Tesseract) so scanned forms work. PDF viewer via pdf.js in React.
- D-A5 Mobile = PWA + Web Push first; native later only if demanded.
- D-A6 Desktop control (UI Automation + vision) is stretch P44, always review-gated.
- D-A7 Orchestration keeps ADR-002: Claude plans/reviews, local routes/executes soft steps; tool loop uses ADK engine (P31) but every tool call goes through the registry.

## Alternatives rejected
- Pixel-coordinate-only browser agent (costly, brittle for 4B local models).
- Docker (any role): heavy on Windows Home, RAM/VRAM pressure; Windows Sandbox is Pro-only; WSL2 kept optional.
- LLM-decided permissions / prompt-only injection defense.
- Adopting CopilotKit runtime (cloud key, TS stack, different from our Python+React design). AG-UI compatibility exposed as an adapter (P41).

## Risks
- Playwright + local model + 6 GB VRAM contention -> ModelResources scheduling, browser worker idle close, one heavy job at a time.
- Google OAuth setup friction -> IMAP path, guided wizard.
- Injection via web pages -> taint policy + red-team suite gating release.
- Scope: strictly phase-gated; each phase ships usable value and has a live acceptance task.

Cross-link: See `docs/decisions/ADR-025-unified-experience.md` for the unified experience & autonomous co-worker architecture (E-*, PE-Series).
