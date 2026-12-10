# SPEC-research (R-*): deep research reports

## R-1 Scope
- Topic cleaned of leads ("do a deep research on", "tell me everything about", "competitor analysis of"); injection phrases removed.
- Lens: `market` (competitors, pricing, positioning, SWOT, size, trends), `academic` (literature, methods, findings, contradictions, gaps), `explainer` (definitions, history, how it works, economics, risks, future, misconceptions). Auto from words; caller may force.
- Depth: `quick` (4 questions, 3 pages each, 0 gap rounds), `standard` (8, 4, 1), `deep` (12, 5, 2). Question cap includes gap questions.

## R-2 Lifecycle
Statuses: `scoping planning awaiting_plan researching synthesizing reviewing ready paused failed cancelled interrupted`.
Active = scoping, planning, researching, synthesizing, reviewing. `awaiting_plan` and `paused` are "waiting" on the board. Resumable = awaiting_plan, paused, failed, interrupted. Terminal = ready, cancelled (cannot be moved again; a late stage of a cancelled run cannot revive it). Restart marks unfinished active rows `interrupted`.

## R-3 Pipeline (each step saved before the next)
1. plan: H1 JSON `{title, sections:[{title, goal, questions[]}]}`; local fallback; rule fallback from lens template. Units = questions.
2. gate: depth `deep` (or setting) -> `awaiting_plan` until approved.
3. research: per unit (max 3 in parallel): 2-3 queries -> gather -> rank (official > paper > web) -> about-subject filter -> fetch (5000 chars, fenced as untrusted) -> notes JSON (L, then H1). Sources are deduped per report with stable numbers `[n]`.
4. gap: H1 reads coverage per section, adds <= 4 questions per round, <= depth rounds.
5. synthesize: per section, only its notes; JSON blocks validated by `answer_view.validate_block`; grounding guard drops uncited numbers.
6. review: executive summary + limitations; section confidence; markdown.

## R-4 Control
Pause (cooperative), cancel (hard), resume (from the first unfinished unit/section), approve plan (= resume from awaiting_plan), edit plan (remove / add questions while awaiting_plan). Budget `research.budget_usd` (default 3, hard 30) -> `failed` with a readable reason, resumable after raising it.

## R-5 Tracking
Work board source `research`: row title `Research: <topic>`, step "Researching 4/9: <question>", progress units done / total, plan checklist = sections. Chat: start card (WorkCard with Pause/Resume/Cancel), finish message with the executive summary and a report link. SSE `research_progress`.

## R-6 Chat intents (only in a chat that owns a research report)
`pause`, `stop`/`cancel`, `resume`/`continue`, `status`, `go`/`approve` (when awaiting_plan), deepen ("go deeper on X", "add a section on Y", "also research Z"), ask (a question that shares terms with the report). Everything else is normal chat.

## R-7 Report
`report` JSON: `{title, summary:[blocks], sections:[{id,title,goal,confidence,blocks,sources:[n]}], limitations:[str], sources:[{n,url,title,trust}], version}`. Markdown export built from it. Page `/research/:id`: TOC rail, progress + controls, sections rendered by `AnswerView`, source chips, ask / deepen box, download markdown, print.

## R-8 Follow-up
`ask(id, question)`: top notes by term overlap -> one call -> cited answer; if best overlap is below threshold the reply says the report does not cover it and offers `deepen`. `deepen(id, instruction)`: H1 returns 1-4 new questions (existing or new section); status back to `researching`; only new units run; only touched sections rewritten; `version` + 1.

## R-9 Brain
Catalog card `deep_research` + skill card `deep-research`; `/research` slash; strong match starts the job in the asking chat (never a loop tool call); disambiguation: "study X" = course, "write a blog" = blog, "analyse stock X" = stock review. Golden rows `tests/golden/routing_research.jsonl`.
