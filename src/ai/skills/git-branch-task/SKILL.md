---
name: git-branch-task
description: create isolated git branch per task before coding changes
when_to_use: a coding task will change files in a git repository
examples: work on a branch | make the change in my repo
tools: delegate, code_task
---
# Git branch per task
1. git switch -c task/<id>.
2. Commit small.
3. Never force-push.
4. Ask approval before deleting files.
