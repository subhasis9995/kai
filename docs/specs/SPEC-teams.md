# SPEC - Agent teams and runtime agents (TM-*), one system with Skill Studio

Tasks: `docs/tasks/TASKS-teams.md`. Decision: `docs/decisions/ADR-027-agent-teams.md`. Related: `docs/specs/SPEC-skillstudio.md` (SK-*).

## Goal
You give Kai a task. Kai works out what it needs: existing skills, existing agents, a team, or something new. If something is missing it creates it (a skill, an agent, a team) for this run, uses it at once, and offers to save it if it proved useful. Skills, agents and teams share one catalog, one safety model, one approval path and one learning loop.

## Layers
| Layer | Is | File | Created by | Live when |
|---|---|---|---|---|
| Tool | code Kai can call | registry | developers only | registered |
| Skill | procedure: steps, tools, checks | `src/ai/skills/<n>/SKILL.md` | Skill Studio (SK-*) | you approve |
| Agent (role) | persona + tools + skills + tier + ceiling | `src/ai/agents/<id>/AGENT.md` | planner (ephemeral) or AgentStudio (saved) | ephemeral: this run; saved: you approve |
| Team | roles + shape + caps | `src/ai/teams/<name>/TEAM.md` or drafted | playbook or planner | this run |

Nothing in this spec creates tools.

## Reused parts (do not rebuild)
| Need | Existing | Where |
|---|---|---|
| Persona + allowlist + ceiling | `AgentScope`, `scope_dict/scope_from` | `agent_scope.py` |
| Fork-join | `BarrierManager` | `orchestrator_barrier.py` |
| Task tree | `Tree`, `TreeRunner` | `decompose.py`, `tree_exec.py` |
| Tools with policy, dry-run | ToolRegistry, policy, executor | `tools_registry.py`, `policy.py`, `executor.py` |
| Tiers, `strict_tier` | gateway | `gateway_llm.py` |
| Durable run, resume | `agent_runner`, `agent_steps` | `runtime_store.py` |
| Board + cancel | `work.py` providers | `work.py` |
| Cards, Selector, overlay | `Capability`, `Catalog.with_candidate`, `Selector` | `onebrain/catalog.py`, `selector.py` |
| Playbook injection | `Brain.playbook_for` | `onebrain/brain.py:335` |
| Skill library (stage/promote/trash/history/`record_use`) | `SkillLibrary` | `skills.py` |
| Need check, lint, review, routing check, trial, hash verify, approve | Skill Studio | `skillstudio/` |
| Journey signals ("save as skill?") | `onebrain/journey.py` | |

## Data model
### TM-D1 `RoleSpec`
`role_id`, `title`, `persona_prompt`, `tools: list[str]`, `skills: list[str]` (skill names, active or ephemeral), `risk_ceiling`, `tier` (`L|H1|H2`), `deliverable`, `max_steps`, `max_cost_usd`, `origin` (`library|adapted|drafted`), `signature` (normalized hash of title + tools + skills, for repeat detection). `to_scope(parent)` -> `AgentScope` with the effective tools of TM-I2.

### TM-D2 `TeamSpec`
`team_id`, `name`, `shape` (`pipeline|fanout_join|debate`), `roles`, `edges`, `caps`, `source` (`playbook:<name>|drafted`), `ephemeral_skills: list[SkillDraft]` (run-scoped skill texts).

### TM-D3 Persistence
Tables `team_run(run_id, chat_id, task_text, team_json, status, cost_usd, started_at, ended_at)` and `team_member(run_id, role_id, status, step, cost_usd, result_json, signature, started_at, ended_at)`; statuses classified in `tests/test_work.py`. Saved roles are folders like skills: `AGENT.md` (frontmatter: title, description, tools, skills, tier, risk_ceiling, deliverable, examples, negative_phrases; body = persona), `meta.json` (status, version, uses, success), `history/`, `verification.json`, `pending/`, `.trash/`. Team playbooks: `TEAM.md` (frontmatter: shape, roles, placeholders, caps; body = how the join works).

## Integration rules (the point of this spec)
### TM-I1 One catalog
`Capability` gains kinds `ROLE` and `TEAM`. They live in a **planner catalog** (`teams/catalog.py`) built from the same `Catalog` class (skills + tools + roles + team playbooks) and queried with the same `Selector`. The **chat** catalog is unchanged except one new user-facing card `team_run`, so existing golden routing does not move. Roles and playbooks get `examples`, `triggers`, `negative_phrases` like skills, so overlay tests (`with_candidate`) and overlap warnings work for them.

### TM-I2 Roles carry skills; permissions never widen
Per member: `effective_tools = (role.tools ∪ ⋃ attached_skill.tools) ∩ parent_tools`; `ceiling = min(role.risk_ceiling, parent_ceiling)`. If a *declared* tool or ceiling exceeds the parent, lint rejects (never silently trims); an attached skill whose tools fall outside the role's effective tools is a lint error. Attached skill playbooks are injected into the member prompt like `playbook_for` (active skills as trusted text; ephemeral skills as quoted run-scoped text, never in the persona). A skill's `tools:` only pins what is offered; it never grants.

### TM-I3 Gap ladder (per subtask, deterministic where possible)
1. Skill covers it (`Selector`, `>= SKILL_MIN`) -> attach to a role.
2. Role covers it (planner catalog, same bar) -> use.
3. Role fits but lacks a skill or tool -> `origin=adapted`: ephemeral variant with the extras (lint again).
4. Nothing fits -> draft an ephemeral role; draft an ephemeral skill **only if** the role needs a repeatable multi-step procedure with a specific tool order (a persona alone is enough for judgement-style roles).
5. Needs a tool Kai lacks, or one that is unhealthy/not connected -> report honestly via the existing `Brain.missing` path; continue with what is possible. Tools are never invented.
The planner prompt receives only the top-k catalog hits per subtask (Selector), not the whole catalog.

### TM-I4 Shared studio helpers
Extract (no behaviour change, existing skill tests are the net): a folder-library base from `SkillLibrary` (stage/promote/trash/history/status/`record_use`), and generic lint helpers (`scan_injection`, secret patterns, regex-bomb timing), review runner, hash-bound `verification.json`, dry-run trial runner, work-board job context from `skillstudio/`. `AgentLibrary` and `AgentStudio` use them; `SkillStudio` keeps its public API.

### TM-I5 Learning loop
After a run: each attached skill -> `SkillLibrary.record_use`; each saved role -> `AgentLibrary.record_use` (success = member finished, deliverable present, no stall, no critic block, no thumbs-down). `retire_candidates` covers roles. A drop in success triggers "improve this skill/agent?" (revise flow with the failure traces). Ephemeral artifacts are tracked by `signature`: seen in >= 2 runs, or the run succeeded and you thumbs-up it, produces a card "Save this agent/skill?".

### TM-I6 Teams feed skills; skills can start teams
- A successful team run that looks repeatable (journey signal) offers "save this procedure as a skill?"; accepting calls `SkillStudio.create(request=<plan + trace summary>, force=True)`.
- Skill frontmatter may have `team: <playbook>`; running that skill step calls `team_run` with the playbook. Lint checks the playbook exists.

### TM-I7 Creation authority
- Only the **planner** drafts, and only **ephemeral** artifacts. Members get no `skill_*`, `agent_*` or `team_*` tools (lint error if a role lists one).
- Saving, editing, deleting, restoring: person only (command, button, REST). No approve tool exists (test).
- Depth cap 2: a member cannot start a team.

## Behaviour
### TM-G1 Team gate (deterministic first)
`single|team`. Team only if: >= 2 independent parts or an independent critic is needed, work exceeds one agent's step cap, and no "just do it yourself" / `/team off`. Tasks owned by a dedicated job (research, study, blog, build) keep their flow; their roles may later come from TeamSpec but the router never re-routes them.

### TM-P1 Planner
1. Gate. 2. Match a playbook (planner catalog). Strong match -> fill placeholders. 3. No match -> Claude H1 (`strict_tier`) drafts a TeamSpec, applying the gap ladder; Claude unavailable -> single agent with a stated reason, never a local fallback. 4. Lint (TM-L); max 2 revisions, then single agent with the reason. 5. Over-cap or above-ceiling plan -> show roster, drafted items, tools with risk and estimated cost, and wait for approval.

### TM-R1 Run shapes
`fanout_join` (parallel, own scratchpad each, barrier, join role; partial results named), `pipeline` (ordered, `needs_revision` loops <= `caps.revisions`), `debate` (bounded rounds + decider). All end with a merge step: one cited answer plus a "who did what, with which skill" trace. A member runs as one `AgentRunner` run with its `AgentScope` and injected playbooks; durable and resumable.

### TM-R2 Isolation
Out-of-scope tool call raises `ToolNotAllowedError`. No two members write the same file (separate workspaces or serialize). Task text and other members' outputs are passed as quoted data. Prompts go via stdin/file, never argv.

### TM-C Caps
Hard: 8 agents/run, depth 2, 3 revisions/edge, 3 ephemeral skills/run, wall-clock and budget (`teams.max_cost_usd`). Auto-approve: <= 4 agents, cost under `teams.auto_approve_usd`, no role above `WRITE_LOCAL`. Stall rule per member; two stalled members end the run with the partial result.

### TM-A Runtime creation
- **TM-A1 Draft**: Claude H1 only, prompts `src/ai/prompts/team_plan.md`, `team_role_draft.md`, `team_skill_draft.md` (+ `claude.` variants).
- **TM-A2 Subset rule**: see TM-I2; rejected, never trimmed.
- **TM-A3 Ephemeral**: stored inside `team_run.team_json`, shown as "drafted" on the board, deleted with the run record, never in library or catalog. Ephemeral artifacts get **lint only** (deterministic, cheap), no review/trial.
- **TM-A4 Promote (saved)**: roles via `AgentStudio` (need check against roles, draft seeded from the ephemeral spec, lint, independent Claude review in fresh context, routing test on the planner catalog overlay, dry-run trial with side effects blocked, preview card, hash-bound approval, `AGENT.md` written, planner catalog refreshed now). Skills via `SkillStudio.create` seeded with the ephemeral text. Edit/delete/restore mirror SK-* (staged `pending/`, `.trash/`, 30-day purge).

### TM-L Lint (code, not opinion)
Tools exist, healthy, not internal; no creation/team tools in a role; subset rule; attached skills exist and fit the role's tools; persona and skill texts: no injection, no secrets, size limits; <= 8 roles; shape/edges valid (one join in fan-out; pipeline cycles only via `revisions`); deliverables named; estimated cost under the hard cap; `team:` references resolve.

### TM-B Vendored BMAD
- TM-B1: personas and phase prompts the Build job uses copied (or rewritten, per PTM-00) into `src/ai/agents/` (as roles with skills where a phase is a procedure) and `src/ai/teams/build/TEAM.md`, with license text and `SOURCE.md`.
- TM-B2: Build job reads them from there; `build/bootstrap.py` no longer needs `npx bmad-method install` or user-level skills when present.
- TM-B3: guard test: the Build job never reads `.claude/skills/bmad*` for personas.

## Surface
- **TM-S1 Chat**: gate-driven or `/team <task>`, `/team off`, `/team go` (approve plan), `/agent new|edit|delete|restore|list|promote <id>`, natural language ("make me an agent that..."), cards for team progress, drafted items and save offers.
- **TM-S2 Work board**: parent row + one row per member (step, elapsed, cost, cancel; "drafted" tag); cancel cascades.
- **TM-S3 REST**: `GET /api/teams/runs[/{id}]`, `POST /api/teams/runs/{id}/cancel|approve-plan`, `GET /api/agents`, `GET /api/agent-pipelines`, `POST /api/agents/author`, `/{id}/trial|review|run|approve|promote`, `DELETE /api/agents/{id}`, `POST /{id}/restore`; audit rows `agent.create|edit|delete|approve`.
- **TM-S4 Tools**: `team_run`, `team_status`, `agent_create|update|delete|restore|list` (writes sit behind the preview approval). Catalog card for `team_run` and `agent_author`; the rest in `LOOP_ONLY` or carded per `tests/test_catalog_coverage.py`.

## Cost and ledger
Every call ledgered with `run_id`, `role_id`, and `skill` if one is attached. Budget reached -> no new members, merge what exists.

## Tests (first, per protocol)
- Gate, planner (playbook match, draft, Claude down -> single, no local fallback).
- **Ladder**: skill covers -> attached, nothing drafted; role covers -> used; role lacks skill -> adapted variant; no fit -> drafted role; procedural gap -> drafted skill; missing tool -> honest report, no invented tool.
- **Permissions**: drafted role/skill above parent tools or ceiling rejected; role listing `skill_create`/`agent_create`/`team_run` rejected; skill tools outside role rejected; effective-tools formula; out-of-scope call raises.
- **Integration**: catalog overlay works for a candidate role; chat catalog and golden routing unchanged; `record_use` called for attached skills and saved roles; same signature in 2 runs -> save offer; successful repeatable team run -> skill save offer calling `SkillStudio.create`; skill with `team:` runs the playbook.
- **Skill Studio unchanged**: all `tests/test_skillstudio_*.py` and `tests/test_skills*.py` pass after the shared extraction.
- Shapes: fan-out partial/cancel/budget; pipeline revisions cap; debate bounded; depth cap.
- Lifecycle: ephemeral gone after run; promote refuses without a person's command and on hash mismatch; no approve tool registered; staged edit serves old version until approval; delete to trash, restore.
- Guards: `tests/test_one_door.py`, `tests/test_catalog_coverage.py`, `tests/test_work.py`, golden `routing_teams.jsonl`, ruff.
- Live (`KAI_LIVE_TEAMS=1`, costs money): brainstorm run where the planner drafts one role and one skill, then you save the role.

## Phases
0 preconditions and spikes (license, AgentRunner/scope injection points, shared-helper audit) · 1 shared extraction + core types/lint/store/fan-out runner · 2 planner, gate, brainstorm playbook, first end-to-end · 3 ephemeral roles and skills + gap ladder · 4 learning loop and skill<->team links · 5 other shapes and playbooks · 6 vendor BMAD · 7 AgentStudio (save/edit/delete), REST, UI · 8 live acceptance.

## Open questions (defaults used, change anytime)
1. Budget per run and auto-approve agent count (default 4).
2. Drafted roles may use write tools up to the parent ceiling (default) vs read-only until saved.
3. UI: chat cards + work board first; a `/agents` gallery later, as a tab on `/skills` (default).
