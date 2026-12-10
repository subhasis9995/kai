# TASKS — Skill Studio Track (PSK-Series)

Same protocol as `CLAUDE.md` (`[ ]` todo, `[~]` in progress, `[x]` done; strict TDD; log to `PROGRESS.md`; update `NEXT`).
Specs: `docs/specs/SPEC-skillstudio.md`. Decision: `docs/decisions/ADR-026-skill-studio.md`.

## Definition of Done for EVERY task here
- Failing test first, then code, then green, then `[x]`, a `PROGRESS.md` line, then `NEXT`.
- Every model call goes through the gateway and the usage ledger (`ref=<skill name>`).
- A new model/tool caller is classified in `tests/test_one_door.py`; new tools need a catalog card (`tests/test_catalog_coverage.py`).
- Zero new ruff findings in touched files.

## S0 Foundations
- [x] PSK-01 · Status fix (`disabled` allowed everywhere, `/skill disable` and REST agree), `add_skill(status=...)`, `test_run` with sandbox offline is unverified (`ok: False`). Tests `tests/test_skills.py`.
- [x] PSK-02 · Immediate catalog refresh: `SkillLibrary.on_change`, `Brain.refresh_now()`, wired in `services.py`. Test: add a skill, next catalog sees it with no TTL wait.
- [x] PSK-03 · `Catalog.with_candidate` overlay; `SkillLibrary` pending (stage/promote/discard) and trash (delete/restore/purge). Tests `tests/test_skills_staging.py`.
- [x] PSK-04 · Dry-run policy mode in the executor (reads run, writes recorded as stubs) + guard in `tests/test_one_door.py`.

## S1 Pipeline (`src/backend/kai/skillstudio/`)
- [x] PSK-10 · Gateway kinds `skill_author`/`skill_review`, `strict_tier`.
- [x] PSK-11 · `need.py` (covered / tool exists / one-off / new).
- [x] PSK-12 · `author.py` + `prompts/skill_author.md` (create and revise modes, JSON repair once).
- [x] PSK-13 · `lint.py` (format, tools, size, injection, secrets, regex bomb, overlap, python AST).
- [x] PSK-14 · `review.py` critic + bounded revise loop (max 2).
- [x] PSK-15 · `routing_check.py` (positives, negatives, golden regression).
- [x] PSK-16 · `trial.py` dry-run + acceptance evaluator + sandbox python.
- [x] PSK-17 · `verify.py` hash-bound `verification.json`; activation guard in `approvals.py`.
- [x] PSK-18 · `service.py` (create / revise / delete) as one work-board job per run.

## S2 Chat and API
- [x] PSK-20 · Tools `skill_create|update|delete|restore|run|list` + catalog card + golden rows `tests/golden/routing_skills.jsonl` + guard classification.
- [x] PSK-21 · Brain wiring: natural language and `/skill new|edit|delete|restore|run|try|approve|rollback`.
- [x] PSK-22 · Preview card (Try it / Edit / Approve / Discard) + text fallback + vitest.
- [x] PSK-23 · REST: author, trial, approve, delete, restore + audit rows.

## S3 Run and learn
- [x] PSK-30 · `record_use` outcome after runs; `/skills` shows version, last used, success rate, max risk.
- [ ] PSK-31 · Improve-this-skill offer from failures. PSK-32 · Janitor purge of trash after 30 days.

## S4 Gallery (optional)
- [x] PSK-40 · `/skills` page (list, detail, diff, trial, enable/disable, delete); agents tab later.

## S5 Acceptance
- [x] PSK-90 · `tests/test_live_skillstudio.py` (`KAI_LIVE_SKILLS=1`, costs money) [USER]. Written and skipped by default; the user runs it.
- [x] PSK-91 · `docs/guides/manual-test-skillstudio.md`.
