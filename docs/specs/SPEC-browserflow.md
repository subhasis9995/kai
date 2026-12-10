# SPEC - Browser flow reliability (BF-*) · PB-series

Goal: a `/browse` task such as "open amazon and search latest offers on mobiles" finishes, or stops with a clear reason, without a wall of
approvals and without wandering. Analysis: `docs/analysis/ANALYSIS-browser-flow-2026-10-06.md` (bug ids B-01..B-15).
Tasks: `docs/tasks/TASKS-browserflow.md`. Builds on A-BR (SPEC-agent.md) and X-B (SPEC-expansion.md).

Non-goals: solving CAPTCHAs; auto-approving purchases, credentials or state-changing submits; replacing the local model by default.

## A. Approvals (B-01, B-09, B-10, B-13)

- **BF-A1 Approve-and-allow**: a browser review card offers "Approve once" and "Approve and allow {domain} for interaction". The second records
  `(domain, 'interact')` through `Grants` (audited, source `review`). Plain "Approve" never creates a grant. The API `POST /api/reviews/{id}/decide`
  accepts `allow_domain: bool`; it is ignored for any tool whose risk is above `WRITE_LOCAL`.
- **BF-A2 Run-scoped allowance**: an optional per-run allowance (default on for `/browse`): after the first approved `interact` on a domain,
  further `interact` calls on that domain in the SAME run are not reviewed. It dies with the run and is shown on the run card.
- **BF-A3 Review explains itself**: the review `reason` names why ("first interaction with www.amazon.com", "submits a form", "untrusted page
  content") and shows the target (role + name + a thumbnail or snapshot excerpt), not just `browser_click ['ref', 'session_id']`.
- **BF-A4 Read-only navigation**: typing into a search field and pressing Enter / `submit=True` there is classified as `WRITE_LOCAL`
  (a GET navigation) when the target is a search input (type=search, role searchbox/combobox, or name/aria-label matching `search`) and the form
  method is GET or unknown-but-same-origin. Anything with a password, payment, file or POST form stays `WRITE_EXTERNAL`.
  Needs a security sign-off task (PB-14) and tests that purchase/login/post forms are NOT downgraded.
- **BF-A5 Review/run linkage**: approving, rejecting and resuming are one server-side operation (`decide` triggers the run's resume via
  `resume_for_review`, which is idempotent: a run no longer waiting on that review is left alone). A second approval of the same review stays a
  Conflict (decision in PB-09: the existing executor contract is kept so a double approval can never look like a double send; the UI treats the
  409 on its follow-up call as "already done"). Cancelling a run rejects its pending reviews, so a review of a cancelled or finished run can no
  longer be approved into an action (it used to execute).
- **BF-A6 Review expiry vs page change**: a pending browser review records the page `url` and a content fingerprint of the target. On approval, if
  the page changed, the action is re-targeted (BF-B1) or the review is returned to the agent as `STALE`, never executed blindly.

## B. Element references (B-02)

- **BF-B1 Re-resolve on replay**: snapshot elements keep `{role, name, type, ordinal, near-text, frame}` next to the ref. Any browser action
  that replays stored args (approval replay, recipes) resolves by ref first, then by role+name+ordinal (same matcher recipes already use), and fails
  with a precise error ("2 matches", "none") only if both fail. Re-resolution by name is allowed only when exactly ONE element matches role + name + nearby text; anything ambiguous fails with `STALE_REF` (never guess a different element).
- **BF-B2 Auto-refresh after navigation**: when a ref lookup misses and the page URL/DOM generation changed, the tool takes one fresh snapshot,
  tries BF-B1, and returns the new snapshot to the agent either way (no `NOT_FOUND` dead end for the model).
- **BF-B3 Refs are unique per session and tied to their page** (B-16, B-17): the ref counter never restarts within a session (the Python
  side seeds each snapshot with the next free number), so a ref from page A can never name an element on page B. The element cache is
  cleared on navigation/reload, so `check_ref` rejects a dead ref BEFORE a review is created, with a `STALE_REF` error that tells the
  agent to take a fresh snapshot. Decision (PB-13): unique numbering replaces a model-supplied `gen`; a `gen` field is kept at most for diagnostics (PB-13b). Implemented as `Session.ref_next` + `BrowserManager.ref_check` + async `check_ref`.
- **BF-B4 Review shows the real target**: a browser review stores the resolved element (role, name, nearby text) at proposal time and
  the card shows it, so the human approves "click link 'Today's Deals'", not "click e5".

## C. Agent effectiveness (B-03, B-04, B-05, B-06, B-11, B-15)

- **BF-C1 Prompt**: `prompts/browser_step.md` states: search = type then submit in the same step; after a navigation take a snapshot; do not repeat an
  action that already succeeded; prefer `browser_read` for information; use the site locale the user asked for; dismiss cookie/region banners.
- **BF-C2 Working memory**: the history given to the model contains (a) a pinned goal, (b) a compact "tried so far" list (action, target,
  outcome, URL) that never drops items, (c) the last 3 observations in full. Old observations are summarized, not cut mid-line.
- **BF-C3 Perception**: snapshot prefers the viewport and primary landmarks (search, nav, results), raises the element cap for result pages, and
  can be filtered (`query="search"`). A `browser_find` / `browser_search_box` style shortcut returns the top matching ref with its role and name.
- **BF-C4 Progress detector**: the loop tracks `(url, content hash)` and the set of actions tried per page. No page change and no new action type
  in N steps (default 6), or a repeated (tool, target) pair twice, is a stall. A stall escalates (local to Claude) once, then asks the user with a
  summary of what was tried.
- **BF-C5 Run-level budget**: `max_steps` (default 25) counts across resumes for one run (`total_steps`), plus a wall-clock cap
  (default 10 min of agent time, excluding waits for the human). Auto-resume is limited to once and never continues past the budget.
- **BF-C6 Tier policy**: setting `browser.agent_tier` = `auto` (default) | `local` | `claude`. In `auto`, a run starts local and escalates on bad
  output, 2 errors, a stall, or low progress; goals containing a purchase/compare/multi-site pattern start on Claude. Escalation is shown on the run
  card and recorded in the ledger.
- **BF-C7 Popups and consent**: detect common cookie/consent/region overlays via the snapshot (role dialog + known button names), try the
  least-privacy-invasive dismiss (reject/close), and never accept marketing/tracking consent. Report when a page needs the human.

## D. Run integrity and visibility (B-07, B-08, B-12, B-14)

- **BF-D1 Step accounting**: `steps` is cumulative for the run (`total_steps`), `cycles` counts resumes; UI shows `N actions, M approvals`.
- **BF-D2 Plain states**: the run card says exactly one of: working, waiting for you (review: what and why), stuck (what was tried, suggestion),
  done, failed (reason). No unexplained "Continue".
- **BF-D3 Retry linkage**: re-running the same goal from the same chat offers to continue the previous run (with its history) instead of
  starting a third.
- **BF-D4 Logs**: one structured INFO line per browser step: `run, step, tool, target, status, review_id, ms, url`; Windows Proactor reset
  noise from closing sockets is demoted to DEBUG; ERROR is reserved for actionable faults.
- **BF-D5 Diagnostics export**: `GET /api/browser/runs/{id}/diagnostics` returns the trace, reviews, grants used, escalation events and timings
  for bug reports (secrets and typed text redacted).

## E. Quality

- **BF-Q1 Reproduction first**: a local fixture site that reproduces a search page (re-rendering SPA search box, cookie banner, results list,
  lazy content, a popup) so every B-id has a failing test before its fix.
- **BF-Q2 Trace regression**: the Amazon run's action sequence (anonymized) is replayed with a scripted model against the fixture; the
  regression asserts no more than K approvals and a finished or clearly-stopped run.
- **BF-Q3 Security tests**: purchase, login, POST, file-upload and password flows are never downgraded by BF-A2/BF-A4; grants are domain-scoped,
  audited and revocable; replayed args never execute against a different element silently.
- **BF-Q4 Acceptance**: live runs recorded in `docs/eval/ACCEPTANCE.md`: (1) fixture search task; (2) one real public search (e.g. a news or
  wiki site) on the local model; (3) the Amazon task with Claude tier and with local tier; success criteria in tasks PB-24/PB-25.
