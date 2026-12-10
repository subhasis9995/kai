# ADR-027 - Agent teams and runtime agents, one system with Skill Studio

Status: accepted in principle 2026-12-04; revised the same day after review (skills, agents and teams are now one connected system, see D2-D6). Spec: `docs/specs/SPEC-teams.md`. Tasks: `docs/tasks/TASKS-teams.md`.

## Context
Kai can already create, change and delete **skills** from chat (ADR-026, Skill Studio: need check -> Claude drafts -> lint -> independent review -> routing test -> dry-run trial -> your approval -> live without restart). Its only multi-role method is the Build job (ADR-024), a fixed BMAD pipeline that depends on `npx bmad-method install` and user-level Claude Code skills.

We want Kai to decide, per task, what it needs and to create it: a **skill** (a procedure), an **agent** (a specialist: persona + tools + skills), a **team** (agents working together), and use them straight away. Building agents as a second, separate feature would duplicate Skill Studio and let the two drift. So this ADR defines how the three layers relate and makes agent creation reuse the Skill Studio machinery.

Parts that already exist and are reused: `AgentScope` (persona, tool allowlist, risk ceiling), `BarrierManager` (fork-join), task trees (`decompose.py`, `tree_exec.py`), tier doctrine (ADR-008 D1), the work board, the policy engine and dry-run mode, the Selector/Catalog (`onebrain/`), `SkillLibrary` (staging, trash, history, `record_use`), Skill Studio lint/review/verify/trial, `Approvals`.

## Decisions

### The three layers
- **D1 Vocabulary.** *Tool* = code Kai can call (fixed; nothing here ever creates tools). *Skill* = a procedure: steps, tools, checks (`SKILL.md`). *Agent (role)* = a specialist: persona, allowed tools, risk ceiling, model tier, and the skills it carries (`AGENT.md`). *Team* = roles plus a shape (`pipeline`, `fanout_join`, `debate`) and caps (`TEAM.md` playbook, or drafted for one run). A skill says **how**, an agent says **who**, a team says **who works together**.
- **D2 Agents carry skills.** A role lists skill names. At run time each attached skill's playbook is injected into that member exactly as `Brain.playbook_for` does for chat (trusted, approved text; ephemeral skills are quoted as run-scoped data). A skill never widens permissions: a member's effective tools are `(role.tools ∪ attached skills' tools) ∩ the parent turn's tools`, risk ceiling is the lower of role and parent.
- **D3 One catalog, one selector.** Roles and team playbooks become capability cards in the same `Capability`/`Selector`/`Catalog.with_candidate` machinery skills use, in a separate planner view so the chat selector and its golden routing do not change. This gives routing tests, overlap warnings and overlay trials for agents for free.

### Intelligence: needing, choosing, creating
- **D4 Gap ladder (build-vs-adopt, per subtask).** The planner resolves in order: (1) an existing skill covers the procedure -> attach it to a role; (2) an existing role fits -> use it; (3) a role fits but lacks a skill/tool -> adapt: an ephemeral variant of it; (4) nothing fits -> draft an ephemeral role, and an ephemeral skill only if the role needs a repeatable multi-step procedure (otherwise the persona suffices); (5) the work needs a tool Kai does not have or cannot reach -> say so (ADR-008 D5), never invent a tool. The existing `check_need` is the model for step 1 and is extended to roles and teams.
- **D5 Spawn only when it pays.** A deterministic gate (independent parts, more than one agent's step cap, no "do it yourself") decides single agent vs team; default single agent.
- **D6 Ephemeral first, saved on a person's say-so.** A drafted role or skill lives for one run, is checked by code (lint, subset rule), is not in the library or catalog, and is labelled "drafted" on the board. It is **saved** only through the same pipeline Skill Studio uses (lint, independent Claude review, routing test, dry-run trial, preview, hash-bound approval). Only a person's command, button or REST call saves; there is deliberately no approve tool. Ephemeral skills promote through `SkillStudio.create` seeded with the drafted text; ephemeral roles through a new `AgentStudio` built from the same shared helpers.
- **D7 Hard limits on creation.** A drafted role/skill can never exceed the parent turn (tools subset, risk ceiling). Creation tools (`skill_*`, `agent_*`) are never in a member's allowlist, so a member cannot create or promote anything; only the planner drafts, and only the user promotes. Depth is 2 (a member cannot spawn a team). Caps on agents, revisions and budget; an over-cap plan needs your approval first.

### Learning loop
- **D8 One feedback loop.** After a run, each attached skill and role gets `record_use(success)` (skills already do). Failures feed the existing "improve this skill?" offer and a new "improve this agent?" offer. If the planner drafts the same kind of role or skill in two runs (signature match), Kai offers to save it, so repeated gaps become library entries.
- **D9 Teams feed skills.** When a successful team run looks like a repeatable procedure (journey signals, `onebrain/journey.py`), Kai offers "save this as a skill?" seeded with the run's plan and trace, handled by Skill Studio. A skill may name a team playbook (`team:` frontmatter), so a procedure can say "run the brainstorm team here".

### Plumbing
- **D10 Storage mirrors skills.** Roles: `src/ai/agents/<role_id>/{AGENT.md,meta.json,history/,verification.json}`; team playbooks: `src/ai/teams/<name>/TEAM.md`. A small shared folder-library base is extracted from `SkillLibrary` (stage/promote/trash/history/status/`record_use`) with no behaviour change to skills, protected by the existing skill tests. Shared lint/verify/review helpers are extracted into a common module the same way.
- **D11 Vendor BMAD, do not depend on it.** The BMAD personas and phase prompts the Build job needs are copied into `src/ai/agents/` and `src/ai/teams/build/` as roles and a playbook, with license notice and `SOURCE.md`, after a license check (PTM-00; if copying is not allowed, rewrite in our own words). The Build job then runs without a global BMAD install.
- **D12 Go through the doors that exist.** Tools only through ToolRegistry + policy engine; model calls through the gateway with strict H1 for planning/drafting/review (no local fallback for those); every call in the usage ledger; every member and creation shows on the work board; new modules classified in `tests/test_one_door.py`; new user-facing tools get a catalog card; new status tables classified in `tests/test_work.py`.

## Consequences
- New package `src/backend/kai/teams/`; shared base extracted from `skills.py`/`skillstudio/`; new tables `team_run`, `team_member`; new tools `team_run`, `team_status`, `agent_create|update|delete|restore|list`; slash `/team`, `/agent`; catalog cards and golden rows; chat cards for teams and agent previews.
- Skill Studio's public behaviour must not change. Its files are currently uncommitted in the working tree, so they should be committed before Teams code starts, to keep the two changes separable.
- ADR-024 stays valid for app building; its BMAD install becomes optional once roles are vendored.
- Cost grows with agent count; mitigations are the single-agent default, ephemeral-lint-only for drafted artifacts, caps, budget stop and plan approval. Live acceptance costs money and is user-triggered (`KAI_LIVE_TEAMS=1`).
- Risks: model-drafted roles/skills could be over-privileged or injected via task text (subset rule, lint, policy engine, task text as quoted data); extraction refactors could break skills (existing tests are the net); planner over-creates (gap ladder prefers reuse, signature check, caps).

## Alternatives rejected
- *Separate agent studio with its own pipeline*: duplicates Skill Studio and diverges.
- *Agents only, no link to skills*: drafted procedures could not be reused or learned from.
- *Let members create skills/agents themselves*: unbounded recursion and privilege growth.
- *Install an agent framework*: duplicates `AgentScope`/barrier/task tree and adds a path around the policy engine.
- *Always spawn a team*: more cost and failure points on linear tasks.
- *BMAD only, installed globally*: wrong shape for brainstorm/research/review and keeps the global dependency.

## Addendum 2026-12-04 (spikes PTM-00, PTM-01; details in `docs/analysis/ANALYSIS-teams-spike-2026-12.md`)
- **Licence:** `bmad-method` and the BMAD repos are MIT (Copyright BMad Code, LLC), but "BMad/BMAD" names and branding are trademarks outside the licence. D11 stands with conditions: keep the MIT text and copyright line, attribute accurately, use our own role and command names, no endorsement wording, re-check each v7 module repo at copy time.
- **Scope hazard:** an `AgentScope` with an empty allowlist currently allows every tool. Team roles therefore always use a new `strict` scope (empty = deny all), added additively (PTM-12), and an empty effective tool set is a lint error.
- **Kinds:** roles and teams use new capability kinds `role` and `team` (the existing `agent` kind means a durable job) and live only in the planner catalog, so chat routing is untouched.
- **Playbooks** reach a member as `pinned` lines, each member gets its own `Ctx`, as the skill trial already does.
