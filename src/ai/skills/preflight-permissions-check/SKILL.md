---
name: preflight-permissions-check
description: Before running tasks that need shell probes or files outside the coder's cwd, verify permissions and paths, and fail fast if they are missing instead of retrying fixes.
when_to_use: a task needs shell access or files outside the workspace
examples: run a coding task's script outside the workspace | read files from another folder for a task
tools: computer_run, delegate
---
# Preflight permissions check

Use when a task needs hardware or system probing (nvidia-smi, Get-CimInstance, venv python) or writes to paths outside the working directory (e.g. docs/ one level above workspace/).

1. Run one cheap probe first (e.g. `nvidia-smi` or `.venv\Scripts\python --version`).
2. Check the target output path is writable from the cwd. Note that CLAUDE.md puts docs/ at the repo root, while the coder cwd may be workspace/.
3. If a probe or path is denied, stop at once. Do not plan further steps or route fix retries. The reviewer will repeat the same FIX and the loop will fail.
4. Report to the user exactly what to allowlist. Example settings.json entries: `PowerShell(nvidia-smi:*)`, `PowerShell(Get-CimInstance:*)`, `PowerShell(.venv\\Scripts\\python:*)`. Also ask for `--add-dir C:\Workspace\ai-automation`. Alternatively, ask the user to paste the command output.
5. Never fabricate hardware numbers. Write the deliverable only from real probe output.