# SPEC - Build (BMAD-driven application development)

IDs: BD-*. Tasks: `docs/tasks/TASKS-build.md`.

## Behaviour
- **BD-1** `/build <idea>` (and `/task` when the text asks to develop an app) starts a durable, chat-owned build job. Small code edits stay on `code_task`.
- **BD-2** Phases in order: bootstrap, brief, PRD, UX (only for UI apps), architecture, story slicing, build, verify, deliver. Each phase is one or more headless `claude -p` runs through the Delegate command builder (`delegate.py build_cmd`), tier H1.
- **BD-3** Workspace must be under `delegate.roots` (empty means deny). Bootstrap runs `git init` and installs BMAD into the project. If node, uv or claude is missing the tool degrades honestly through `probe=` and says what is missing.
- **BD-4** Planning phases run in draft mode: write the artifact, list open questions and assumptions inside it, never wait for a live answer.
- **BD-5** Gates (setting `build.gates`, default: after PRD, after architecture, after story slicing, at epic acceptance). At a gate the job is `awaiting_approval`. Approve continues; Request changes re-runs that phase with the comment.
- **BD-6** Build phase runs ready stories in `tickets.toml` order, one `bmad-build-auto ticket <id>` per story, on a branch per epic, clean tree required. Stories inside an epic run unattended.
- **BD-7** Nothing is pushed, deployed or published without an explicit approval through the existing policy engine.

## Loop limits (loop engineering)
- **BD-L1** At most 3 revisions per planning phase. A fourth request is refused and the gate stays open: approve as it is, fix by hand, or stop.
- **BD-L2** At most 3 build attempts per story and 3 review cycles; BMAD's own review-repair cap (5) ends in `blocked`.
- **BD-L3** Stall: two consecutive attempts of a story that ended with the same reason (a story that simply did not finish counts as one reason), or left the same non-empty change (newest commit plus `git diff --stat HEAD`), stop the story. A blocked attempt is reverted by BMAD, so an empty change alone is not a stall.
- **BD-L4** Money and time: `--max-budget-usd` per run (`delegate.budget_usd`), per-job `build.budget_usd` (default 10, hard max 30), monthly cap through the delegate gate, idle timeout 300 s, job wall clock. Every run is recorded in the usage ledger with `feature="build"`.
- **BD-L4b** Wall clock: `build.wall_minutes` (default 240) of active run time per job; waiting at a gate does not count.
- **BD-L5** A stop is never silent: status `blocked`, the reason and the failing story are stored, chat is told, resume continues from the first unfinished story and gives the stopped story a fresh set of attempts (it is reopened with `tickets.py mark <ref> draft`). Startup runs `mark_interrupted`.

## Tracking
- **BD-T1** Board state comes from the BMAD ticket tree (read-only). Kai changes statuses only through BMAD's own `tickets.py mark`.
- **BD-T2** API `/api/build` (POST, GET, GET {id} with board and artifacts, `/approve`, `/changes`, `/pause`, `/resume`, `/cancel`).
- **BD-T3** UI `/build` and `/build/$id`: phase stepper, kanban, artifact viewer, cost and attempt counters, log tail, action buttons. Chat card links to it. Row on the work board.

## Chat
- **BD-C1** `/build <idea>` starts a build in the chat that asked. `/task <text>` starts one too when the text is app-sized (an app, website, dashboard, game, API, CLI, bot, product or "I have an idea ...") and `build.on_task` is not off; any other `/task` keeps the old task path.
- **BD-C2** In that chat: `go` approves the open gate, `changes: <comment>` revises the gated phase, `pause`, `stop`, `resume`, `status` control the job. Another chat's build is never touched.
- **BD-C3** The chat gets a card with a link to `/build/<id>` when the job starts, at every gate (what to review, revisions used), when it is done, and when it stops (the reason and how to resume).
- **BD-C4** The brain can pick the `build_app` tool for a strong, whole-product request ("use BMAD", "build a complete ... app", "plan and build ..."); it is registered behind a probe for claude, git, uv and npx, risk WRITE_EXTERNAL. A script, one file or a small game is not this: it stays on `code_task`.

## Engineering standards (PBD-23)
- **BD-S1** Every build prompt carries the same rules (`standards.RULES`): structured readable code, no source file over 300 lines (tests 500), docstrings/Javadoc on public code, the standard setup per stack (Python pyproject or requirements, Java Maven, Node package.json, a `.gitignore`), configuration and secrets from `.env` with a committed `.env.example` and `.env` ignored, a README with Overview, Setup, Configuration, Usage, Tests and structure, tests for new behaviour. The stories prompt makes the first story the project setup and the last one the README; the architecture prompt names the layout, build tool and `.env` approach.
- **BD-S2** Bootstrap writes the same rules into the project's own `CLAUDE.md` as a managed block (the rest of the file is kept), so every run in that folder, including BMAD's subagents, reads them.
- **BD-S3** The verify phase runs `standards.check` (plain file inspection, no model): file size, README sections, stack build file, `.gitignore`, `.env` handling, hard-coded secrets, Python/Java documentation. Findings go to a `standards` fix run, at most 2 rounds; what is still open is written to `_bmad-output/verification/standards.md` and counted in `flags.standards`, so the reviewer sees it at the epic gate. A final check runs after review, tests and retrospective.
- **BD-S4** The check never fails a build on its own: the human at the epic gate decides, with the report in front of them.
- **BD-S5** Plain `/task` work follows the same rules: `workspace.prepare_task_branch` writes the managed block into the task folder's CLAUDE.md (the coder CLI reads it for every step), and when the task finishes `task_standards.enforce` checks the folder and sends up to 2 fix runs through the coder; what is left is recorded in the task trace as `standards`.

## Document changes (PBD-22)
- **BD-D1** Before a reviewer's "request changes" rewrites the documents, they are copied to `_bmad-output/.revisions/<phase>-<n>/` (never listed as documents). `GET /api/build/{id}/artifact/previous?path=` returns the latest earlier copy or 404. The page shows a line diff with a toggle back to the final text.
