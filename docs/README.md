# Kai documentation

| Start here | What it is |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | The current architecture: layers, one brain, tools and policy, memory, durable verticals, data model, quality gates, work tracks, known debt |
| [HANDOFF.md](HANDOFF.md) | How to pick the project up: commands, verified state, open work, rules, gotchas |
| [HANDOFF-async.md](HANDOFF-async.md) | The async runtime: finished migration, working rules, optional cleanup |

| Folder | Contents |
|---|---|
| `decisions/` | Architecture decision records (`ADR-001` and up) and plans. Why things are the way they are |
| `specs/` | Requirements per track (`SPEC-*.md`, requirement IDs such as `A-*`, `E-*`, `C-*`), plus `ASYNC-STANDARDS.md` and the stream schema |
| `tasks/` | One task file per track (`TASKS-*.md`) and `PROGRESS.md`, the append-only log whose last `NEXT` line says where to resume |
| `analysis/` | Reviews and root-cause analyses, each with a status line saying what became of it |
| `guides/` | User and tester guides: setup, study courses, manual test scripts |
| `eval/` | Acceptance checklist, red-team corpus and report |
| `security/` | Threat model |

Resume protocol and per-track pointers: `../CLAUDE.md`.
