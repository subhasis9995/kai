# TASKS — Ideas for you (PIX-01+)

Spec: `docs/specs/SPEC-ideas.md` (IX-*). Same protocol: TDD, mark `[x]` when green, log in PROGRESS.md.

| ID | Status | Task | Spec | Deps |
|---|---|---|---|---|
| PIX-00 | [x] | Remove the "Mail triage" routine, its 37 cards and the onboarding starter spec | IX-R3 | - |
| PIX-01 | [ ] | Profile fields `role, industry, employer, experience_years, goals, lenses, avoid` + migration + API + tests | IX-P1 | - |
| PIX-02 | [ ] | Lens catalogue + role presets (`ideas_lenses.py`), with defaults per role | IX-P2 | PIX-01 |
| PIX-03 | [ ] | Settings → Profile "About you" form (role chips, goals, lens chips, avoid) | IX-P3 | PIX-01, PIX-02 |
| PIX-04 | [ ] | Welcome step 1 "About you" (reuses the PIX-03 form), skippable | IX-O1 | PIX-03 |
| PIX-05 | [ ] | Empty-profile card "Tell Kai about you" on Today; no ideas until a role or lens is set | IX-O2 | PIX-01 |
| PIX-10 | [ ] | Signal sources: GitHub trending, HF trending models/spaces, Product Hunt, Reddit "is there an app" RSS, Show HN; each returns dated items; failures logged | IX-S1, IX-S2 | - |
| PIX-11 | [ ] | Per-lens signal gather + rank by freshness and embedding similarity to the profile | IX-G1 | PIX-02, PIX-10 |
| PIX-12 | [ ] | `src/ai/prompts/idea_studio.md` + `IdeaStudio.run(day)`: one H1 call (L fallback), JSON per IX-G3, ledger-logged | IX-G2, IX-G3 | PIX-11 |
| PIX-13 | [ ] | Guards: cited source required, numbers must appear in the cited text, 30-day dedupe, avoid/dismissed topics | IX-G4, IX-G5 | PIX-12 |
| PIX-14 | [ ] | Scheduler job `idea_studio` after morning_brief + ai_research; work board row | IX-G1 | PIX-12 |
| PIX-20 | [ ] | Today "Ideas" deck: lens tabs, why now / why you / first step / effort, source chips | IX-T1 | PIX-12 |
| PIX-21 | [ ] | Idea actions: more like this, not for me (+reason), save to goals/to-do, discuss | IX-T2 | PIX-20 |
| PIX-22 | [ ] | Retire: idle-brain ideas off by default, no live facts; dream notes moved to Settings → Brain | IX-R1, IX-R2 | PIX-20 |
| PIX-30 | [ ] | Feedback → lens weights + topic cooldowns; preference proposals for lenses | IX-F1, IX-O3 | PIX-21 |
| PIX-31 | [ ] | Sunday review line for ideas | IX-F2 | PIX-30 |
| PIX-40 | [ ] | Live acceptance: fill the user's profile, run once, user rates 5 ideas (≥3 useful = pass) | all | PIX-14, PIX-21 |
