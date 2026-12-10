# ADR-024 - BMAD-driven Build job, tracked in Kai's own UI

Status: accepted (plan approved 2026-12-02). Spec: `docs/specs/SPEC-build.md`.

## Context
`/task` maps to `code_task` (`src/kai/coder.py`): one headless Claude call per step. It has no product planning, no review or test loop and no stage tracking, so application development is weak. BMAD (v7) supplies the missing method as skills: brief, PRD, architecture, ticket slicing, `bmad-build-auto`, code review, e2e tests, retrospective. The skills are already installed user-level; the project side (`_bmad/`) is not.

## Decisions
- **D1 Native tracker, not the BMAD UI.** `bmad-method-ui` targets the V6 layout (`sprint-status.yaml`), the web version needs Postgres and Docker, neither has an orchestrator API or approval gates. BMAD Tracker (Object Edge) has no public install or API. Kai's CSP is `frame-src 'self'`, so another origin cannot be embedded. A small `/build` page that reads the v7 ticket tree is less work than adapting any of them.
- **D2 Own thin driver, not `bmad-loop`.** `bmad-loop` needs tmux (experimental psmux on Windows) and is early beta. We borrow its contract ideas: story outcome read from plan frontmatter, `blocked` as the escalation signal, review cycles capped at 3.
- **D3 Planning runs in draft mode** (open questions written into the artifact, human answers at the gate). Confirmed by the PBD-00 spike (2026-12-02): brief-to-ticket-tree took 161 s and about 0.8 USD; one story built in 162 s for about 0.9 USD.
- **D4 Copy the research-job pattern** (`src/kai/research/`) and the delegate runner (`src/kai/delegate.py`) rather than inventing a new job model.
- **D5 Bounded loops with a visible stop** (SPEC-build BD-L1..L5).

## Consequences
New package `src/kai/build/`, new table `build_job`, new route `/build`. New module must be classified in `tests/test_one_door.py`; new tools need a catalog card or a `LOOP_ONLY` entry; the table needs a work-board provider (`tests/test_work.py`). Requires Node 22+, uv and the Claude CLI (all present on this PC as of 2026-12-02: node 24.14, uv 0.11.7, claude 2.1.330).
