# Product track (PR-xx) - review 2026-11-30

Review and rationale: `docs/analysis/REVIEW-product-2026-11-30.md`. Same protocol as the other tracks. (IDs PR-xx here are this track's; the research track's old PR-01..PR-13 lives in its own file.)

- [x] PR-00 · Fast-forward master to `claude/focused-brahmagupta-lgvdc0` (study, research, notes, blog live on master)
- [x] PR-01 · Research and blog pages scroll; main pane scrolls; print whole page; real markdown heading sizes · ui Research.tsx, Shell.tsx, styles.css
- [x] PR-02 · Send any item to chat: `Attachments.add_text`, `chat_share.py` (`POST /api/chat/share`, loaders research/study/blog/note), Add to chat buttons · test: tests/test_chat_share.py, ui AddToChatButton.test.tsx
- [x] PR-03 · Research quality: row/stat-level number guard with whole-token match, gap-round allowance, 12k page text, local notes escalate to Claude when thin · test: test_research_engine.py, test_research_service.py
- [x] PR-04 · Study topic pinning: `study/entity.py` + `src/ai/prompts/study.entity.md`, official-site queries, product relevance filter, focus line in every prompt, "create a study on" parsing, named product defaults to intermediate · test: tests/test_study_entity.py, test_study_service.py
- [x] PR-05 · Study depth: 14 pages x 16k, batched parallel notes (<=160), 400-word sections, effort floor medium for long-form kinds, lessons borrow nearest notes · test: test_study_lesson.py, test_study_entity.py
- [x] PR-06 · Real diagrams: architecture flowchart + sequenceDiagram required in technical lessons; validator allows quoted labels, <br/>, architecture-beta, 40 nodes; two repairs · test: test_study_assets.py
- [x] PR-07 · Colour: Mermaid base theme palette (light/dark), lesson gradient banner + index, section kind colours/icons, callouts and keypoint chips, scroll default · test: ui SectionReader.test.tsx
- [x] PR-08 · Blog: Mermaid fences fixed, five research tracks, `research_digest` to writer and editor, new writer/editor/visuals prompts · test: test_blog_service.py
- [x] PR-09 · Skills: technical-blog-writing rewritten; new product-research, trending-news, ai-trends-tracker, learn-new-topic · test: tests/test_daily_skills.py
- [~] PR-10 · One goal-progress rule for GoalTracker and Goals (milestones first, then tasks) · built; tests written but NOT run (machine too slow) - run before marking [x]
- [~] PR-11 · Goals (progress, next milestone, overdue) and relevant notes in chat context · built; tests written but NOT run (machine too slow) - run before marking [x]
- [~] PR-12 · `/goal` and `/plan` chat commands · built; tests written but NOT run (machine too slow) - run before marking [x]
- [~] PR-13 · Global search over goals, notes, research, study, blog, documents · built; tests written but NOT run (machine too slow) - run before marking [x]
- [~] PR-14 · Goals page: Discuss in chat (`POST /api/goals/{id}/discuss`), linked items · built; tests written but NOT run (machine too slow) - run before marking [x]
- [~] PR-15 · Navigation: Co-worker / Learn / Workspace groups, one inbox route, dead pages removed · built; tests written but NOT run (machine too slow) - run before marking [x]
- [~] PR-16 · Command palette quick capture (note, ask, research, study) · built; tests written but NOT run (machine too slow) - run before marking [x]
- [~] PR-17 · Composer "From Kai…" library picker using /api/chat/share · built; tests written but NOT run (machine too slow) - run before marking [x]
- [x] PR-18 · Backups: daily job with retention, /api/backups, Settings > Backups · test: tests/test_backup_api.py (22 pass), ui BackupsSettings.test.tsx
- [x] PR-19 · Auth: non-loopback bind auto-generates a token (or refuses with KAI_AUTO_TOKEN=0), /api/health/security · test: tests/test_security_bind.py
- [ ] PR-20 · Live acceptance [USER]: a real "study Vertex AI Agent Engine" course and a standard deep research, checked by eye (spends money)
- [ ] PR-21 · "Used context" chips under each chat answer
- [ ] PR-22 · Documents and mail threads as share kinds; shared items exempt from the 14-day purge
- [ ] PR-23 · Today and brief show goals due and overdue
- [ ] PR-24 · Empty-state pass on every list page
- [ ] PR-25 · Optional Google grounding in study and research search (setting, cost shown)
