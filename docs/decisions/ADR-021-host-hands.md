# ADR-021 - Host hands: chat can use the user's real PC (2026-11-30)

## Context
"Find my system RAM, hardware and GPU" got "I cannot run any command". The only executor was the AppContainer sandbox
(`computer_*`: python/node/git, no shell, no network, no host access), nothing routed "my computer" requests to it, and the
toolless paths (ladder, reply) answered. The user wants any PC request to work: hardware questions, create files and
folders, clean temp, empty the recycle bin, flush DNS, and so on. Nothing hard-coded per question.

## Decision
1. **General host access through the ToolRegistry + policy engine** (ADR-006), package `kai/host/`:
   `host_query` (READ, read-only PowerShell, refuses anything else), `host_shell` (any PowerShell, risk per call),
   `host_fs_list/read/write/delete` (structured; delete goes to the Recycle Bin). The model writes the commands.
2. **Risk per call from a classifier** (`host/classify.py`): READ (looks), WRITE_LOCAL (writes inside the allowed folders,
   harmless upkeep such as `ipconfig /flushdns`), DESTRUCTIVE (deletes, kills, services, registry, installs, anything outside
   the allowed folders, and **anything not understood**) = always a review card with the exact command; **denied** (disk wipe or
   format, deleting drive/system/profile roots, turning off antivirus or firewall, credential stores) = refused before review.
3. **Elevation is explicit**: a command failing for lack of rights says so; `elevated=true` is always reviewed and shows a
   Windows UAC prompt. Never silent.
4. **On by default**, off switch `computer.host_access` (probe, ADR-008 D5); allowed folders default to home, %TEMP% and the
   sandbox workspace, override with `computer.host_roots`.
5. Output is untrusted (a file's content can never steer the run); scripts go to PowerShell in a temp file (never argv).
6. Routing: curated cards `host_query`/`host_shell` (one family: picking either pins all `host_*`, and a same-family runner-up
   does not weaken a pick), `/pc` and `/computer`, `computer`-flavoured `personal`/`action` intents in `understand.md`,
   `host_query`/`host_fs_*` READ tools allowed in plans (`THINK_TOOLS`), prompts tell the model it can use this PC.

## Consequences
- The classifier is a guard against honest model mistakes, not a sandbox; the review card is the safety. Cautious default:
  unknown = asked, never silently blocked.
- Deviation from the plan: no separate `computer_run` agent card; the two tool cards + family pin do the same job with less code.
- Windows only (PowerShell); elsewhere the tools are absent and listed as degraded.
