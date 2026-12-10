# ADR-018: Deep research skill

Status: accepted (user ask 2026-10-10). Spec: `docs/specs/SPEC-research.md`. Tasks: `docs/tasks/TASKS-research.md`.

## Context
The user wants to hand the assistant any topic and get back a PhD-grade research document: competitor / market analysis, literature-style review, or "everything I do not know about X". The run is long, so it must be trackable in chat, stoppable, resumable, and later questions must be answerable from what was found. The result must render in the app as a smart report, not a wall of text.

## Decisions
1. **A skill AND a brain capability.** `skills/deep-research/SKILL.md` (the playbook the brain reads, like `technical-blog-writing`) plus a catalog card `deep_research` (kind AGENT) with en/bn triggers and the `/research` slash word. Every origin reaches it through the one brain (ADR-015); the tool `deep_research` is registered in the ToolRegistry (ADR-006 / D5 probe rules not needed: it really runs).
2. **Same job framework as blog/study.** Durable SQLite rows, each unit and stage checkpointed, restart marks `interrupted`, `resume` repays nothing, money meter via `StudyLLM(feature="deep_research")` so the usage ledger stays whole (A-U). Blog/study are not refactored (regression risk, not asked for).
3. **Evidence first.** Plan -> per-question research (search, rank, read, cited notes) -> gap pass -> per-section synthesis from only that section's notes -> review. A number or table/chart cell that is not in the section's notes is dropped (grounding guard). Thin coverage is reported, never hidden.
4. **Real pause.** Pause is cooperative (stops after the current unit, nothing lost). Cancel is hard. Both and Resume are generic work-board actions (`/api/work/{source}/{id}/pause|resume|cancel`), so chat card, Activity Tasks tab and the report page share them.
5. **Plan approval** for `deep` depth by default (setting `research.approve_plan`: `deep` | `always` | `never`). The plan can be edited (remove / add questions) before money is spent.
6. **Output = answer-view blocks per section** (existing catalog and React renderer), numbered source chips, confidence per section, markdown export, print page. No new block types.
7. **Follow-ups**: `ask` (answer from stored notes, cited, honest when not covered) and `deepen` (add questions, research only those, re-write only affected sections, version+1).
8. **Activity Tasks tab** (same request): work board gets history, remove (hide only; outputs are kept), clear finished, resume. `work_dismissed` table.

## Consequences
New package `src/kai/research/`, prompts `research.*`, UI `/research`, `/research/:id`, Activity > Tasks. Classification entries in `tests/test_one_door.py` and `tests/test_work.py`. Live acceptance costs money (about USD 2-5 per deep run) and is user-gated.
