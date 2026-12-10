# SPEC — Skill Studio (SK-*): create, change, delete and run skills from chat, verified, live without restart

Tasks: `docs/tasks/TASKS-skillstudio.md`. Decision: `docs/decisions/ADR-026-skill-studio.md`.

## Context
Kai has a skill library (`src/backend/kai/skills.py`, folders `src/ai/skills/<name>/{SKILL.md,meta.json,history/}`), slash admin commands (`_skill_cmd` in `_chat_routing.py:398`), a REST API (`library_api.py`), a catalog that turns every `SKILL.md` into a capability card (`onebrain/catalog.py: skill_cards`), and an approval gate (`approvals.py`: injection scan + sandbox + activate). What is missing:

| Gap | Today |
|---|---|
| Natural-language authoring | You must hand-write SKILL.md (`/skill add <name>` + text). |
| Quality gate | None for chat-created skills: `add_skill` makes it `active` at once, no test, no review. |
| Delete | None (only `archived`). |
| Live without restart | Files are read from disk, but the brain's catalog is cached 60 s (`CATALOG_TTL`, `brain.py:56`), so a new skill can take up to a minute to be pickable. |
| Run by name | A skill can only be picked by the selector; no `/skill run <name>`. |
| Honest verification | `SkillLibrary.test_run` returns `ok: True` when the sandbox is offline (`skills.py:367`), a false pass. |
| Status bug | `/skill disable` writes `archived`; REST writes `disabled` but `STATUSES` rejects it (`library_api.py:12`). |
| Size trap | Catalog keeps `body[:2000]`, `playbook_for` uses `[:1500]`: steps past that are silently ignored. |

Goal: you say "make me a skill for X" in chat; Claude writes it; Kai proves it as far as it can be proved; you try it safely; you approve; it is callable on your next message. Same flow for change and delete.

Decisions already made with you: **always Claude (H1) writes and reviews** (never local, never Gemini fallback); **activate only after passing automatic checks + a trial run + your OK**; **playbooks plus sandboxed Python** are both allowed.

## Honest answer to "100% correct"
No system can prove that a model-written natural-language playbook behaves right on every future input. What Kai can guarantee is split in two:

**Guaranteed before activation (checked by code, not opinion)**
1. Format valid, name safe, size within what the brain actually reads (<= 1500 chars of steps).
2. Every tool it names exists, is healthy, and is not internal; its highest risk level is shown to you.
3. No injection patterns, no secrets, no unsafe python; python parses and runs only in the sandbox.
4. Routing: its own example prompts pick it, its "not for this" prompts do not, and **no existing capability's routing changes** (golden prompts re-run with the candidate added).
5. An independent second Claude review (fresh context) finds no unmet requirement; max 2 revision loops.
6. A trial run with side effects blocked produces a trace that satisfies the acceptance checks Claude wrote with the skill.
7. What was tested is exactly what goes live: the verification report is bound to the SKILL.md hash; activation refuses on any mismatch.

**Not guaranteed, so handled after activation**: behaviour on unseen inputs. Covered by your trial run, per-run success tracking (`record_use`), lessons joined as "Known pitfalls", a prompt to improve the skill when its success rate drops, version history and one-command rollback.

## Flow

```
"make a skill that ..."  (or /skill new <idea>)
 0 need check ........ already covered? one-off? -> say so, stop (no skill made)
 1 draft (Claude) .... SKILL.md + frontmatter + tools + test prompts + acceptance checks (+ python)
 2 static lint ....... format, tools, size, injection, secrets, python AST, overlap with other skills
 3 review (Claude) ... independent critic vs your request, <= 2 revise loops
 4 routing test ...... positives pick it, negatives do not, golden set unchanged
 5 trial run ......... dry-run policy: reads allowed, writes recorded not executed; python in sandbox
 6 preview card ...... you see steps, tools+risk, test table, trace; Try it / Edit / Approve / Discard
 7 approve ........... hash-checked -> status active -> catalog refreshed now -> callable next message
```
Modify and delete use the same pipeline (modify stages a candidate beside the live version; the live one keeps serving until you approve).

## Step 0: is a skill even needed? (`skillstudio/need.py`, deterministic first)
Run the existing `Selector` over the catalog with the request text.
- Strong match to an existing skill (score >= `SKILL_MIN`): reply "you already have `<name>`; run it, or change it?" (offers edit flow).
- Strong match to a plain tool/agent card (e.g. stock review, research, blog): reply that Kai already does this; no skill.
- One-off request with no repeated procedure: do the work, offer "save this as a skill?" afterwards (journey signals already exist in `onebrain/journey.py`).
- Otherwise: continue. At most one round of clarifying questions (max 2 questions) when the request is ambiguous.

## Step 1: draft (Claude only)
- New kinds `skill_author`, `skill_review` added to `HEAVY_KINDS` in `gateway_llm.py:23`; calls pass a new `strict_tier=True` so `ask()` never falls back to local or Gemini (`gateway_llm.py:124-133`) and never remaps off Claude (`remap_tier`). If Claude is unavailable or the mode is local-only: answer "Skill authoring needs Claude; not available right now", create nothing.
- Prompt `prompts/skill_author.md`: user request, list of real tools (name, one line, risk) from the registry, two good example skills (`python-tdd`), the format rules, size limit, and the output JSON. User-pasted text is marked as data, not instructions.
- Output JSON: `name`, `description`, `when_to_use`, `examples[]`, `triggers[]`, `negative_phrases[]`, `tools[]`, `body` (numbered steps, when to ask the user, what to confirm before side effects, output format, failure handling), `tests`: 3+ positive prompts, 3+ negative prompts, one sample input, `acceptance[]` (each check is machine-checkable on the trace, e.g. `calls:mail_search`, `not_calls:mail_send`, `output_has:<heading>`, or `judge:<criterion>`), optional `python`.
- Bad JSON twice: stop with the raw reason (no silent fallback). Each call ledgered with `ref=<skill name>`.

## Step 2: static lint (`skillstudio/lint.py`, no model)
name regex + not existing (unless editing) + reserved words; frontmatter keys; `description` non-empty; body non-empty and steps inside the first 1500 chars; `tools` all in `ToolRegistry` and healthy and not `internal`/`LOOP_ONLY`; max risk computed; `scan_injection` (reuse `approvals.py`); secrets patterns (keys, tokens); each `triggers` regex compiled and timed against a long string (regex bomb); overlap warning using `hash_embed`/real embedder vs other skill descriptions; python: `ast.parse`, banned imports (os.system, subprocess, socket, requests...) flagged, runs only through `computer.run` sandbox.

## Step 3: independent review
Second Claude call, new context, given only the user's request, the draft and the lint report. Returns `{verdict, unmet_requirements[], ambiguities[], risky_steps[], suggested_fixes[]}`. A revise loop (author applies fixes) runs at most 2 times, then the remaining issues are shown to you instead of hidden.

## Step 4: routing test (`skillstudio/routing_check.py`)
Build `Catalog` with the candidate overlaid (`Catalog.with_candidate`, new, in `catalog.py`) and a `Selector` over it. Assert: every positive prompt has the skill as top pick with score >= `SKILL_MIN`; no negative prompt does; the pinned golden prompts from `tests/golden/routing*.jsonl` (loaded into a runtime copy under `src/ai/` or read from tests path in dev) keep the same top pick. Failure feeds back to the author loop.

## Step 5: trial run (dry-run)
Run the skill through the brain with `use="skill:<name>"` against the sample input, using the overlay catalog (a draft is unhealthy in the real catalog, so it needs the overlay). Tool calls go through the existing ToolRegistry/executor but under a **dry-run policy**: read tools execute, anything above READ is replaced by a recorded stub ("would call X with args"). First task of the track: inspect `executor.py` / `agent_scope.py` and add the dry-run mode there (one policy engine, no side door; guard test in `tests/test_one_door.py`). Acceptance checks are evaluated on the trace; `judge:` checks use one Claude call. Python blocks run via `SkillLibrary.test_run` with the sandbox; **fix `test_run` so sandbox-offline means `ok: False, reason: unverified`**, which makes code skills non-activatable until the sandbox is available.

## Step 6 and 7: preview, approve, go live
- Preview card (answer-view block; plain-text fallback with `/skill approve <name>`): name, what it does, example phrases, tools with risk, steps, checks table (lint, review, routing n/n, regression 0 changes, trial trace, python sandbox), buttons Try it (re-run on your own input, still dry-run) / Edit (say what to change) / Approve / Discard.
- Files: candidate is written as `status: draft` plus `verification.json` (sha256 of SKILL.md, per-check results, model call ids). Approve goes through the existing `Approvals` gate so `scan_injection` and the sandbox hook run again, then activation requires `verification.hash == sha256(SKILL.md)`.
- Immediate availability: `SkillLibrary` gets an `on_change` callback; `Brain` gets `invalidate_catalog()` that forces the next `catalog()` to rebuild synchronously (skip the 60 s TTL). Add/edit/delete/enable all call it. No restart needed (already true for disk reads).

## Modify
"Change the standup skill so it also lists blockers" -> read current text -> `skill_author` in revise mode -> same lint/review/routing/trial -> unified diff preview (reuse `diff_versions`) -> approve -> `edit_skill` (history + version bump, `provenance.last_modified_by="chat"`). Candidate is staged in `skills/<name>/pending/SKILL.md`; the active version serves until approval. Rollback: `/skill rollback <name> [v]` (exists in library; add chat command).

## Delete
`/skill delete <name>` or natural language -> confirmation card showing dependents (routines/journey priors that reference `skill:<name>`) -> move to `skills/.trash/<name>-<timestamp>/` (not removed) -> catalog invalidated. `/skill restore <name>`. Janitor purges trash after 30 days (`svc.janitor.add(..., daily=True)`). Shipped skills (source `hand`) need an extra "yes, delete a built-in" confirm.

## Run next time
1. Natural language: selector picks it by `triggers`/`examples`; playbook injected by `playbook_for` (existing).
2. Explicit: `/skill run <name> <input>` (new slash mode `run` in `request.py` SLASH, hints `skill:<name>`), also "use my standup skill".
3. Sees it: `/skills` list (add version, last used, success rate, risk). Gallery UI in phase S4.
After each run: `record_use(name, success)` (success = no failed step, no critic block, no thumbs-down). When `retire_candidates` or a success-rate drop triggers, Kai offers "improve this skill?" which runs the Modify flow with the failure traces as input.

## Safety rules
- Skills are trusted text that steer runs; a skill never widens permissions: policy engine and approvals still gate every tool by risk; `tools:` only pins which tools are offered.
- Every model call goes through the gateway and the usage ledger; every skill change writes an audit row (`skill.create|edit|delete|approve`).
- Path traversal blocked by the existing name regex; new tests cover it for delete/restore/pending.
- No new table with a `status` column (use `meta.json` + `verification.json`), so `tests/test_work.py` classification is not triggered.

## Tasks (new file `docs/tasks/TASKS-skillstudio.md`, specs `docs/specs/SPEC-skillstudio.md` as SK-*, ADR `docs/decisions/ADR-026-skill-studio.md`; add one paragraph to `CLAUDE.md`)
Strict TDD, `[ ]/[~]/[x]`, log in `PROGRESS.md`, update NEXT.

**S0 Foundations**
- PSK-01 Status fix: `disabled` allowed everywhere; `/skill disable` and REST agree; `add_skill(status=...)`; `test_run` sandbox-offline -> unverified. Tests in `tests/test_skills.py`.
- PSK-02 Immediate catalog refresh: `SkillLibrary.on_change`, `Brain.invalidate_catalog()`, wired in `services.py`. Test: add a skill then `decide` picks it with no wait.
- PSK-03 `Catalog.with_candidate` overlay + staged `pending/` support in `SkillLibrary` (stage, promote, discard) + trash/restore/purge.
- PSK-04 Dry-run policy mode in the executor + guard in `tests/test_one_door.py`.

**S1 Pipeline (`src/backend/kai/skillstudio/`)**
- PSK-10 Gateway: kinds `skill_author`/`skill_review`, `strict_tier`; Claude-down -> honest refusal. `tests/test_skillstudio_gateway.py`.
- PSK-11 `need.py` (covered / tool exists / one-off / new). `tests/test_skillstudio_need.py`.
- PSK-12 `author.py` + `prompts/skill_author.md` + JSON schema, repair once, revise mode. Fake-Claude fixtures.
- PSK-13 `lint.py` (all lint rules, python AST). `tests/test_skillstudio_lint.py`.
- PSK-14 `review.py` critic + bounded revise loop.
- PSK-15 `routing_check.py` positives/negatives/golden regression.
- PSK-16 `trial.py` dry-run + acceptance evaluator + sandbox python.
- PSK-17 `verify.py` hash-bound `verification.json`; activation guard in `approvals.py`.
- PSK-18 `service.py` orchestrating create / revise / delete; one work-board job per run (cancel, step, elapsed) per the work-tracking rule.

**S2 Chat and API**
- PSK-20 Registry tools `skill_create`, `skill_update`, `skill_delete`, `skill_restore`, `skill_run`, `skill_list` (risk: create/update/delete = WRITE behind the preview approval) + catalog card `skill_author` + golden rows `tests/golden/routing_skills.jsonl` + `tests/test_catalog_coverage.py` and `tests/test_one_door.py` classification.
- PSK-21 Brain wiring: natural language "make/change/delete a skill" and `/skill new|edit|delete|restore|run|try|approve|rollback`; `request.py` SLASH update; `_chat_routing._skill_cmd` refactored to call the service.
- PSK-22 Preview card block + approve/discard/try/edit actions; text fallback. Vitest for the card.
- PSK-23 REST: `POST /api/skills/author`, `/{name}/trial`, `/{name}/approve`, `DELETE /api/skills/{name}`, `POST /{name}/restore`; audit rows.

**S3 Run and learn**
- PSK-30 `record_use` outcome wiring after runs; `/skills` shows version, last used, success rate, max risk.
- PSK-31 Improve-this-skill offer from failures; PSK-32 janitor purge of trash.

**S4 Gallery (later, optional)**
- PSK-40 `/skills` page (list, detail, version diff, trial, enable/disable, delete); agents tab as a follow-up.

**S5 Acceptance**
- PSK-90 `tests/test_live_skillstudio.py` (`KAI_LIVE_SKILLS=1`, costs money): create, trial, approve, run, edit, delete, restore with real Claude.
- PSK-91 `docs/guides/manual-test-skillstudio.md` (user steps below).

## Test plan
Automated (all with a scripted fake Claude, no network):
- Unit: lint (each rule, plus path traversal, regex bomb, oversized body, steps past 1500 chars, unknown/internal tool, python with banned import), need-check outcomes, schema repair, hash binding (edit after test -> activation refused), status mapping, trash/restore/purge, overlay catalog.
- Pipeline: happy path; reviewer finds unmet requirement -> revise -> pass; two failed revisions -> shown unresolved, not hidden; Claude down -> nothing written; bad JSON twice -> clean error; routing positives/negatives; golden regression catches a greedy trigger; dry-run never executes a WRITE tool (assert on registry spy); python skill with sandbox offline -> not activatable.
- Live-without-restart: build `Brain` with services, create a skill through the tool, next `decide` picks it, edit it, next call sees v2, delete it, next call no longer sees it; all within one process, no TTL wait.
- Guards: `tests/test_one_door.py`, `tests/test_catalog_coverage.py`, golden routing, ruff clean on touched files.
- UI: vitest for preview card and (S4) gallery; `tsc`, `eslint`.

Manual (you, `docs/guides/manual-test-skillstudio.md`):
1. Say "I want a skill that summarises my unread mail from one sender and drafts, but does not send, a reply." Check the need-check does not trigger a duplicate, the preview shows `mail_search` and `mail_draft` but not `mail_send`, and the trial trace shows the send was never attempted.
2. Press Try it with your own sender; Approve; in the next message ask for it in plain words; then `/skill run <name> ...`.
3. Say "also list attachments"; confirm a diff preview, approve, confirm v2 live and v1 in history; `/skill rollback`.
4. Ask for a second, overlapping skill; confirm the overlap warning.
5. Delete, confirm it is gone from `/skills` and routing, then `/skill restore`.
6. Turn Claude off (local-only mode) and ask for a skill; confirm the honest refusal.

## Verification commands
```powershell
.venv\Scripts\python -m pytest tests/test_skills.py tests/test_skillstudio_*.py tests/test_one_door.py tests/test_catalog_coverage.py -q
.venv\Scripts\python -m ruff check src/backend/kai/skillstudio src/backend/kai/skills.py
.venv\Scripts\python -m pytest -q
```
UI: `npm --prefix src/ui run test`, then `tsc` and `eslint`.

## Open risks
- Dry-run policy touches the executor (shared by every agent): keep it opt-in per call and covered by the one-door guard.
- The `judge:` acceptance checks cost a model call; keep them to the few that cannot be checked on the trace.
- Raising the 1500/2000 char playbook limits is out of scope; lint enforces it instead.
