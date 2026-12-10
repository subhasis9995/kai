# TASKS — Freshness Track (PF-Series)

Same protocol as `TASKS.md` (`[ ]` todo, `[~]` in progress, `[x]` done, `[!]` blocked; strict TDD;
log to `PROGRESS.md`; update `NEXT`).
Trigger: chat `4de725d0b882` (2026-10-07) — "today's HDFC share price" answered from model memory (~₹700, "2024"),
then the 4B critic rewrote the answer with its own review notes. Brain must never answer live facts from memory.

## Goal
If a draft answer is stale, ungrounded or hallucinated, Kai fetches fresh evidence FIRST, regenerates from that evidence, and only then answers.
Never ship critic prose. Never ship a live-data answer with no fresh source.

## Definition of Done for EVERY task here
- Strict TDD; every model call metered in the usage ledger; every fetch through `ToolRegistry` + `Executor`.
- Tier doctrine (ADR-008 D1): L classifies, H1 (Claude) regenerates on escalation. Zero new ruff findings.

## Design (one loop, five gates)
1. **Date anchor** — `Ctx.today` ("Today is 2026-10-07 (Wed), IST") injected into the agent system prompt AND every critic/verifier prompt. Model must treat it as truth over its training date.
2. **Freshness classifier** — `freshness.py` `classify(goal) -> FreshnessNeed{live|recent|stable}`. Rules first (price, rate, score, weather, today, now, latest, current, news, "who is the CEO", dates), L model only if rules are unsure. `live` = must have a fetch from this run.
3. **Pre-answer gate** — in `Cognition` before `Final`: if need is live/recent and `hist` has no successful `RESULT` from a fetch tool (web_search / browser / quote / stock_analysis) → reject Final, force a fetch step (inject "You must fetch before answering"), escalate to H1 after 2 skips.
4. **Post-draft verify gate** — replace the free-form critic swap. Critic returns verdict only (`stale|ungrounded|hallucinated|ok` + claims list). On any bad verdict: run **Refetch loop** (search the unverified claims / the original query, max 2 rounds, budgeted), then **regenerate the answer from the evidence only** (H1 if L failed twice). Draft is never patched by critic text.
5. **Answer guard** — final text must (a) quote a source + fetch time for live facts ("₹X on NSE, as of 14:32 IST, source: …"), (b) not contain reviewer phrases ("must be revised", "draft answer", "hallucinat"), (c) not contradict the date anchor. If fetch fails: say "could not fetch live price right now" — never guess.

## Tasks
### Date and critic hardening
- [x] PF-01 · `Ctx.today` + system-prompt line; critic prompt gets date + "refined_text must be a user-facing answer, not a critique" · test: critic sees 2026 date; agent prompt contains today · NOTE: `src/backend/kai/freshness.py today_line`, `Cognition._build_history`, `metacognition.py`; `tests/test_freshness.py`, `tests/test_metacognition.py`
- [x] PF-02 · Reject critic `refined_text` that looks like reviewer prose (phrase list + no-answer-to-query check) → keep draft, mark unverified · test: the exact 4de725d0b882 text is rejected · NOTE: `Cognition._critic_gate` + `freshness.looks_like_review`; `tests/test_freshness_brain.py::test_reviewer_prose_as_refined_text_is_replaced_by_a_caveat_on_the_draft`
- [x] PF-03 · Log critic/verifier calls in the usage ledger (feature `critic`) · test: ledger row exists after a turn · NOTE: `services.py` critic now calls `gateway.ask(..., feature="critic")` so every critique lands in the ledger

### Classifier and gates
- [x] PF-10 · `freshness.py` rule classifier (en + bn keywords, tickers, "today/now/latest/current/aaj/ekhon") + L fallback · test table of 40 goals · NOTE: rules-only in `Cognition` (the optional local-model `ask` hook exists in `freshness.classify` but is not wired, to avoid a model call per turn); `tests/test_freshness.py`
- [x] PF-11 · Pre-answer gate in `Cognition`: live/recent need with no fresh tool RESULT → forced fetch step; honest failure text when fetch fails · test: scripted model that answers from memory is overridden and fetches · NOTE: `Cognition._finalize`; `tests/test_freshness_brain.py` (memory answer overridden, honest failure)
- [x] PF-12 · Quote tool `market_quote` (Indian stocks first: NSE/BSE symbol resolve incl. "hdfc stck" → HDFCBANK, via resolver.py; source page parse behind probe, falls back to web_search + browser snapshot) · spec D5: not registered unless probe passes · test: typo query resolves, result carries source+timestamp · NOTE: `src/backend/kai/market.py` (Yahoo search + chart, 2 hosts, NSE first), registered in `services.py`; `tests/test_market.py`
- [x] PF-13 · Verifier verdict schema `{stale, ungrounded, hallucinated, claims[]}`; gate no longer swaps text · test: verdict drives refetch, never rewrites · NOTE: critic verdict drives refetch; refined_text only used when it is not reviewer prose; `tests/test_freshness_brain.py`

### Refetch and regenerate
- [x] PF-20 · Refetch loop (max 2 rounds, claims-targeted queries, budget + usage) · test: bad draft → 1 search → corrected facts in evidence · NOTE: `Cognition._finalize` refetch loop (max 2, second on Claude)
- [x] PF-21 · Regenerate-from-evidence step: prompt = goal + date + evidence only, "answer using ONLY these sources; say unknown if absent"; escalate L → H1 on second failure · test: final cites evidence number, not draft number · NOTE: the rerun re-answers from its own fresh tool results with the FRESH_NOTE; `tests/test_freshness_brain.py::test_critic_notes_never_replace_the_answer...`
- [x] PF-22 · Answer guard (source + as-of time for live facts, banned reviewer phrases, date-contradiction check) · test: guard blocks "2024"/"must be revised" outputs · NOTE: source line, stale-year check; `tests/test_freshness_brain.py` stale-year tests

### Surface and proof
- [x] PF-30 · Chat meta chip: `fresh · source · as of HH:MM` or `unverified` (ChatPanel/MessageBubble) · test: vitest · NOTE: `src/ui/src/features/chat/MessageBubble.tsx FreshnessChip`, `_chat_answer.py` meta; `FreshnessChip.test.tsx`
- [x] PF-31 · Replay test of chat 4de725d0b882 scenario end-to-end with scripted models and fake search (price must come from fetched evidence) · NOTE: `tests/test_freshness_chat.py`
- [x] PF-32 · `brain_eval` scenario `freshness` (stale draft → refetch → correct) scored 0-100 · NOTE: `brain_eval._freshness` scenario
- [x] PF-33 · Live acceptance · NOTE: run 2026-10-07 on a second server (port 8788) with the real local model: 'todays hdfc stck share price' gave INR 702.75 from market_quote with source and exchange time, meta.freshness=fresh; 'reliance share price now' gave INR 1,207.70 after one refetch; 'explain recursion' untouched. The older server on 8787 still gave the old wrong answer until restarted. Known: a 4B model can echo the previous turn's price when the next message is 'hi' in the same session (history carry-over, not the freshness gate)

## Order
PF-01 → PF-02 → PF-03 (kills today's bug) → PF-10 → PF-11 → PF-12 → PF-13 → PF-20 → PF-21 → PF-22 → PF-30..33.

## Risks
- 4B critic is weak: verdict only, never authors text; H1 regenerates.
- Fetch sources flaky (yahoo failed in run 60ad505e32be): `market_quote` tries 2 sources, then honest failure.
- Cost: classifier rules-first, refetch capped at 2 rounds, usage ledger on every call.
- Web text is untrusted: evidence stays inside `<<<UNTRUSTED>>>` wrappers, tainted-run rules unchanged.
