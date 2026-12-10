# Manual test: Teams (PTM-90, needs you)

Costs money (real Claude CLI, roughly USD 1-3). Nothing is saved unless you say so.

1. Automatic part: `$env:KAI_LIVE_TEAMS="1"; .venv\Scripts\python -m pytest -m live tests/test_live_teams.py -s`
   Expect: a brainstorm team starts, finishes `done` or `partial`, and prints its roster and answer.
2. In chat type: `brainstorm ideas for a tool that tracks customer promises`.
   Expect a team card (Researcher, Advocate, Critic ...). If the plan has more than 4 agents it waits: press **Start** or send `/team go`.
3. If the planner drafted a role or skill for this run, the card says "drafted for this run". After it finishes you get an offer:
   `/agent promote <run> <role>` or `/team save-skill <run>`. Run the offered command: you see a preview with Try it / Approve / Discard.
   Press **Approve** (or `/agent approve <name>`). The agent is now in `/agent list`.
4. Ask the same kind of task again. Expect the saved role to be reused, tagged as yours rather than "drafted".
5. Check refusals: `/team off`, "do it yourself" and a short one-line question must NOT start a team.
6. Check safety: `/agent delete <name>` asks first, goes to trash, `/agent restore <name>` brings it back.
7. Record the result in `docs/eval/ACCEPTANCE.md` and mark PTM-90 `[x]` in `docs/tasks/TASKS-teams.md`.
