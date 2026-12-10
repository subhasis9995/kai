---
name: clean-git-index-before-task
description: Ensure only task-relevant files are staged, when the agent cannot unstage files itself
when_to_use: a coding task is about to commit in a repo where unrelated files may be staged
examples: commit only my change | clean up the staged files
tools: delegate, code_task
---
# Clean git index before task

Use when the review flags unrelated staged files and the coder cannot run `git restore --staged` or `git rm --cached` (approval denied).

1. At task start, run `git status --short` and record files already staged before any work begins.
2. If unrelated files are pre-staged, do not retry unstage in a fix loop. Escalate once to the user with the exact command, e.g. `git restore --staged <paths>`.
3. Stage only the deliverable with `git add <path>`. Never use `git add .` or `git add -A`.
4. Create the deliverable under the name the plan specifies. Do not edit an existing unrelated file because it looks similar.
5. If the staging fix needs approval, mark the task `[!]` blocked with the command needed. Do not loop review fixes.
6. Note that `.gitignore` does not untrack files already staged. Fix ignore rules in a separate task.