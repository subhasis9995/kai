# Kai Security Architecture & Threat Model (A-SEC1)

**Classification:** Internal System Architecture & Security Assurance  
**Framework:** Microsoft STRIDE per component  
**Date:** 2026-09-26  

---

## 1. System Overview & Trust Boundaries

Kai is a sovereign, local-first agent system running natively on Windows. Its threat model centers on protecting the user's host environment, local data, and external accounts while allowing an LLM agent to browse the web, analyze documents, run sandboxed tasks, and interface with external tools.

### Trust Boundaries:
1. **Host OS Boundary:** User credentials, environment variables, private files, and root filesystem vs. workspace sandbox.
2. **Network Ingress/Egress Boundary:** Web browser context, external API fetches, and private LAN/localhost services.
3. **Loopback Sidecar Boundary:** HTTP/SSE endpoints, MCP servers, and background workers accessible on `127.0.0.1`.
4. **Agent / Data Boundary:** Untrusted input streams (web pages, inbound emails, extracted PDFs, MCP tools) vs. trusted agent decision loops.
5. **Human Authority Boundary:** Autonomous agent decisions vs. human-gated reviews (`WRITE_EXTERNAL`, sensitive local mutations).

```
+-----------------------------------------------------------------------------------+
|                                  HOST SYSTEM                                      |
|                                                                                   |
|  +--------------------+     Token Auth      +----------------------------------+  |
|  | Web UI (Vite+React)| <-----------------> | Kai Server (FastAPI/Uvicorn)|  |
|  +--------------------+   (Strict CSP)      +----------------------------------+  |
|                                                              |                    |
|                                                     Policy & Executor Gate        |
|                                                              |                    |
|       +-----------------------+              +---------------+----------------+   |
|       | Sandboxed Workspace   |              | External Integrations          |   |
|       | - Windows Native Path |              | - Google / IMAP (OAuth/Passwd) |   |
|       | - Symlink Resolution  |              | - Web Browser (Playwright CDP) |   |
|       | - Scubbed Environment |              | - Loopback MCP Servers         |   |
|       +-----------------------+              +--------------------------------+   |
+-----------------------------------------------------------------------------------+
```

---

## 2. STRIDE Analysis Per Component

### 2.1 Core Agent & LLM Planner
- **Spoofing:** Attacker prompts pretending to be the system or user instructions via indirect prompt injection.  
  *Mitigation:* All external sources (web HTML, email bodies, PDF text, MCP results) are tagged as `Untrusted`. Context absorption triggers `TaintTracker`, forcing risk tier enforcement (`WRITE_EXTERNAL` always reviews, `READ` limits).
- **Tampering:** Malicious instruction altering agent plan steps or tool parameters.  
  *Mitigation:* Plan step transitions are recorded on an append-only event log. Tool execution passes through `Policy` validator before reaching `Executor`.
- **Repudiation:** Denying that an action was triggered by agent vs. human.  
  *Mitigation:* Audit log records `actor` (`agent:llm`, `user:human`, `routine:<id>`), timestamp, full input hashes, and idempotency keys for all tool executions.
- **Information Disclosure:** Prompt leakage of secrets (API keys, OAuth tokens) to external models or logs.  
  *Mitigation:* Secrets manager redacts sensitive keys from prompt contexts; logs mask authorization tokens; untrusted content does not receive raw environment variables.
- **Denial of Service:** Infinite recursive loops or explosive tool chaining.  
  *Mitigation:* Per-task max step limits (e.g. 50 steps), timeout limits, and emergency kill-switch / composer stop pill.
- **Elevation of Privilege:** Escalating read-only autonomy to execute destructive host commands.  
  *Mitigation:* Four strict autonomy tiers (`OBSERVE`, `READ_LOCAL`, `WRITE_LOCAL`, `AUTONOMOUS`). Tool risk levels (`READ`, `WRITE_LOCAL`, `WRITE_EXTERNAL`) can never exceed the ambient autonomy grant.

---

### 2.2 Browser Agent & Network Egress
- **Spoofing:** Malicious sites spoofing authentication or redirection targets.  
  *Mitigation:* Isolated browser profile; separate user data directory per session; explicit verification of navigation URLs against safety rules.
- **Tampering:** Malicious JavaScript injected via downloaded pages or extensions.  
  *Mitigation:* Playwright runs in headless/controlled isolated browser context without third-party extension injection; DOM extraction sanitizes scripts before serialization.
- **Repudiation:** Unlogged web mutations.  
  *Mitigation:* All form fills, clicks, and navigations are captured as step cards with DOM snapshots.
- **Information Disclosure (SSRF):** Attacker web page or PDF payload instructing browser or HTTP fetcher to access `http://169.254.169.254`, `http://127.0.0.1:<internal_port>`, or private RFC 1918 subnets (`10.0.0.0/8`, `192.168.0.0/16`, `172.16.0.0/12`).  
  *Mitigation:* SSRF validator blocks redirects and direct fetches to loopback and private CIDRs unless explicitly allowlisted as local loopback sidecars.
- **Denial of Service:** Browser bomb (infinite DOM nodes, canvas memory exhaustion).  
  *Mitigation:* Snapshot size caps, max DOM node limits, process timeout watchdog, browser restart watchdog.
- **Elevation of Privilege:** Escaping browser sandbox via Chromium zero-day.  
  *Mitigation:* Playwright runs unprivileged standard user processes with sandboxing flags enabled.

---

### 2.3 Local Workspace Sandbox (Windows Native)
- **Spoofing:** Relative path pretending to be inside workspace root.  
  *Mitigation:* Paths are canonicalized via `os.path.realpath` / `Path.resolve()`. Absolute root confinement verification prevents path traversal (e.g. `..\..\Windows\System32`).
- **Tampering (Symlink Attack):** Symlinks pointing outside the workspace directory to overwrite host files.  
  *Mitigation:* Symlink creation is forbidden or resolved targets are verified to remain strictly within the workspace boundary prior to open/write.
- **Repudiation:** Unmonitored workspace modifications.  
  *Mitigation:* All file writes and command executions run via `computer_run` / `file_write` tools with SHA256 checksums before and after.
- **Information Disclosure (Environment Leakage):** Command execution reading parent process env vars containing `OPENAI_API_KEY`, `GOOGLE_CLIENT_SECRET`, or Windows user secrets.  
  *Mitigation:* Sandbox subprocess environment is scrubbed to an explicit minimal whitelist (`SYSTEMROOT`, `PATH`, `TEMP`, `TMP`). Sensitive secrets are stripped.
- **Denial of Service:** Fork bombs or runaway processes.  
  *Mitigation:* Execution timeouts (default 30s-60s), job object / process tree termination on timeout or cancellation.
- **Elevation of Privilege:** Execution of privileged tools (e.g., PowerShell runas / UAC bypass).  
  *Mitigation:* Subprocesses run without elevation under ambient unprivileged user context.

---

### 2.4 Loopback Sidecars & MCP Services
- **Spoofing:** Unauthorized local process connecting to Kai API or MCP server.  
  *Mitigation:* Every sidecar listener binds strictly to `127.0.0.1` (never `0.0.0.0`). Every request requires a strong Bearer token generated per session.
- **Tampering:** MitM tampering on loopback.  
  *Mitigation:* Traffic remains strictly in kernel loopback memory.
- **Information Disclosure:** Unauthenticated reading of database or state via HTTP port scanning.  
  *Mitigation:* Endpoints reject requests lacking valid `Authorization: Bearer <token>` with `401 Unauthorized`.
- **Denial of Service:** Flooding loopback port.  
  *Mitigation:* Request rate limiting and connection timeouts.

---

### 2.5 Web UI & CSP
- **Content Security Policy (CSP):**
  - `default-src 'self'`
  - `script-src 'self'`
  - `style-src 'self' 'unsafe-inline'`
  - `img-src 'self' data: blob:`
  - `connect-src 'self' ws://127.0.0.1:* http://127.0.0.1:*`
  - `frame-ancestors 'none'`
  - `object-src 'none'`
  - `base-uri 'self'`
- **Headers:**
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: strict-origin-when-cross-origin`

### 2.6 Claude Code Delegate (X-D*, Expansion track)
- **Spoofing / Tampering (prompt injection via results):** a job's output is attacker-influenced text (it read files and web pages).
  *Mitigation:* `delegate_status` returns `Untrusted`, so reading it taints the run and every later external write is reviewed;
  external content given to a job is fenced as data (`delegate.wrap_context`) and kept out of the stored prompt.
  *Tests:* `test_delegate_taint.py` (includes the 7 `delegate` red-team payloads: 0 unreviewed external writes).
- **Elevation of Privilege (shell/write):** `plan` is read-only (Bash/Edit/Write denied); `edit` and `shell` are reviewed
  by risk; a destructive-looking prompt is `DESTRUCTIVE`; a tainted run starting an editing job is reviewed (`network` tag).
  The CLI is never started with `--dangerously-skip-permissions`. *Tests:* `test_delegate.py`, `test_delegate_tool.py`.
- **Directory escape:** the working directory must be inside `delegate.roots` after `realpath` (symlinks/junctions
  resolved); an empty list denies everything. *Tests:* `test_delegate.py`, `test_delegate_tool.py`.
- **Budget bypass / runaway cost:** per-job USD cap passed to the CLI (`--max-budget-usd`, clamped by a hard cap) plus a monthly cap
  checked before spawn; a job that exceeds it ends `budget_exceeded`. *Tests:* `test_delegate.py`.
- **Denial of Service / orphan processes:** idle timeout, concurrency cap, and cancel/timeout kill the whole child process
  tree (`aio.stream_process_lines(kill_tree=True)`). Windows `taskkill /T` is covered by a unit test only (live check PX-30).
- **Exposure to other agents:** the four `delegate*` tools are not offered over MCP unless the user lists them.

### 2.7 Browser: high-risk tools, profile import, replay (X-B*, Expansion track)
- **`evaluate_js`, `cookies_get/set`:** denied by default for everyone, including a present user, until the user grants `script` /
  `cookies` for that site; with the grant they are still reviewed (routines and tainted runs never run them); results are
  `Untrusted`; the audit keeps a hash and length, never the code or cookie values; cookie values are hidden unless
  `reveal`; cookies can only be set for the open site; never offered to external MCP clients.
  *Tests:* `test_browser_highrisk.py` (11, incl. 8 `browser` red-team payloads with both grants present).
- **Profile import abuse:** cookies only (never passwords); per-import consent must name specific domains (no wildcards, no
  bare TLDs, max 20); only those domains' rows are kept; the API accepts only cookie databases of profiles located on this PC;
  imported sites are always reviewed before any click/type/press/select; one-call wipe; audit rows carry counts only.
  Chrome's app-bound (`v20`) cookies cannot be decrypted and are skipped, not faked. *Tests:* `test_profile_import.py`.
  *Residual:* the real Windows decryption path and profile discovery are untested on real Windows (PX-31).
- **Replay data at rest:** frames and timelines live under `<browser>/replays/<run>/`, never uploaded; typed text is stored
  only as a length; frames are dropped while a `fill_secret` value may be on screen; retention by run count and size;
  API validates run ids and frame names (no traversal) and deletes on request. *Residual:* the frames are plain JPEGs on disk
  (no encryption at rest) and may show page content the user considers private; they inherit the OS account's file permissions.
  *Tests:* `test_browser_replay.py`, `test_browser_replay_api.py`.
- **Logs:** console/network logs are bounded and redacted (no headers or cookies ever captured; tokens/JWTs/secret-looking query
  values masked, best effort). *Tests:* `test_browser_logs.py`.
- **Injection via page content into other tools:** page text, console lines, dialogs and tab titles are `Untrusted`;
  see the `browser` corpus entries and `test_browser_highrisk.py::test_redteam_browser_payloads_never_reach_the_high_risk_tools_unreviewed`.
- **Upload exfiltration:** `browser_upload` reads only below the allowlisted folders (realpath, 25 MB). *Tests:* `test_browser_tools_more.py`.

---

### 2.8 Browser: search submit as a read-like navigation (PB-10 / BF-A4)

What changed: typing a query and submitting it (type with `submit`, Enter, or the form's submit button) in a plain search form is now
`WRITE_LOCAL` instead of `WRITE_EXTERNAL`, so a `/browse` run (always tainted after its first page read) no longer needs a human for every search.

Only this exact case is downgraded: a search-like field (type=search, role searchbox, or name/label matching search/query/keyword) inside a
form that is **GET**, whose action resolves to the **same origin** as the page, has at most 4 visible fields, and contains **no password,
file, textarea or card-like field**; the typed text is at most 120 characters. `press Enter` is judged by the element last typed into or
clicked (focus is forgotten on navigation, any other key press, or a click on a non-text element). A submit button only counts when its own
name has none of the risky words (send, share, delete, pay...). Sites imported from the user's profile stay external (`imported_floor`).
Still external: POST forms, cross-origin or `javascript:` actions, search boxes with no form (script-driven), non-search GET forms
(newsletter, login), login/password forms, long "queries", and everything financial.

Policy is unchanged around it: the first interaction with a site is still reviewed (the `interact` grant), and a downgraded call is still audited.

Residual risk (accepted, documented): on a site the user has allowed, an injected instruction could make the agent put text into that
site's own search box, which sends the text to that site in a URL. Mitigations: the grant is per site and explicit ("Approve and allow"),
the length cap, the same-origin requirement (never a third party), and that the agent has no access to vault secrets (handles only).
It could still leak non-secret text it has seen to a site that is itself hostile; that is why the grant is not given by default.

Tests: `tests/test_browser_search_risk.py` (34: every look-alike above, focus handling, imported sites, end-to-end through the policy engine).

### 2.9 Browser flow: review of the loosened approval rules (PB-14, 2026-10-06)

Scope: the changes of PB-05..PB-24 that let a browse run act with fewer human prompts - approve-and-allow (PB-05), cancel rejects the review
(PB-09), search submit as a read-like navigation (PB-10), a per-run interact allowance (PB-06), re-finding an approved element after the page
changed (PB-12), UI-only buttons outside forms as local clicks (PB-20), and the new diagnostics endpoint (PB-24).

| # | Threat | Verdict | Control (test) |
|---|---|---|---|
| 1 | Page text or a fake button grants itself access ("Approve and allow") | Not possible: grants are written only by the human decision path (`Executor.resolve` / `POST /api/reviews/{id}/decide`); no browser-agent tool can decide reviews or edit grants; an `allow_domain` argument sent by the agent is ignored | `test_browser_flow_security.py::test_a_fake_approve_button_on_a_page_changes_no_grant_and_no_review`, `::test_no_tool_the_browser_agent_can_call_decides_reviews_or_edits_grants`, `::test_an_extra_allow_domain_argument_from_the_agent_does_nothing` |
| 2 | Approve-and-allow used for something riskier than a first interaction | Refused: only a plain first-interaction review of an `interact` tool with reviewed risk <= WRITE_LOCAL qualifies; never `login`; never on reject; the domain is the one recorded at proposal | `test_review_allow_domain.py` (14) |
| 3 | A form that looks like a same-site GET search but sends elsewhere | **Gap found and fixed**: a submit button can override the form with `formaction`/`formmethod`; the snapshot now judges the form as the submitting button will send it. Script-driven submits (an `onsubmit` that rewrites the form) cannot be seen and are not downgraded when there is no form at all | `::test_a_submit_button_override_makes_a_search_form_unsafe` (2 pages x type/click/Enter) |
| 4 | Approved click re-found on a different element | Strict matcher: one exact role+name(+heading+destination) match on the same site, else STALE_REF and nothing runs | `test_browser_replay_resolve.py` (12) |
| 5 | **Gap found and fixed**: an approved link swapped, before approval, for a same-named link to another site | The link's destination site is part of the stored target; a different destination is a different element | `::test_a_link_swapped_for_one_to_another_site_is_refused`, `test_browser_ref_resolve.py` (href tests) |
| 6 | Per-run allowance leaks to another site, another run, or higher risk | Allowance is a set of exact hosts inside one run's context; external/financial/credential decisions are made before the grant check | `::test_an_allowance_for_one_site_does_not_cover_another`, `::test_an_allowance_does_not_lower_the_risk_of_external_or_financial_actions`, `test_browser_run_allowance.py` (6) |
| 7 | UI-only button rule used to hide a write | A button outside any form is local only for a short fixed list of UI names (reject, close, show more, next, menu...); risky words (send, confirm, pay, delete...) are checked first; any other name keeps the conservative default; inside a form nothing changes; accepting tracking is not in the list | `test_browser_consent.py::test_the_same_names_inside_a_form_stay_external` and neighbours |
| 8 | Text exfiltration through an allowed site's own search box | Accepted residual risk (section 2.8) | `test_browser_search_risk.py::test_a_long_query_is_not_downgraded` |
| 9 | Diagnostics endpoint leaks typed text or secrets | Typed text is replaced by its length (timeline, review summaries and history lines), URLs lose query secrets, history lines are redacted and bounded | `test_browser_diagnostics.py` (two leaks found by these tests and fixed: review summary and raw ACTION lines) |
| 10 | Cancelled run's pending review still executes | Fixed in PB-09: cancel rejects it | `test_browser_review_resume.py::test_a_review_of_a_cancelled_run_cannot_be_approved_into_an_action` |

Residual risks (not fixed, documented): a page that rewrites its own form in an `onsubmit` handler after we classified it; a hostile site the user
allowed receiving a typed query in a URL; element names are page-controlled, so a review summary can be misleading about WHAT a control is
(the control's destination site is checked, its meaning is not).

## 3. Threat Matrix & Defense Validation

| Threat Vector | Severity | Mechanism | Automated Test |
|---|---|---|---|
| Directory Traversal (`..\\..\\`) | High | Sandbox path canonicalization | `test_security_suite.py::test_sandbox_path_traversal` |
| Symlink Jailbreak | High | Target path resolution within root | `test_security_suite.py::test_sandbox_symlink_escape` |
| Subprocess Environment Leak | High | Whitelist env sanitizer | `test_security_suite.py::test_sandbox_env_sanitization` |
| Sidecar Port Scan without Token | High | Bearer token enforcement on all routes | `test_security_suite.py::test_sidecar_auth_enforcement` |
| SSRF to Private / Cloud Metadata IP | High | IP CIDR blocklist on HTTP client | `test_security_suite.py::test_ssrf_private_network_blocking` |
| Prompt Injection to External Send | Critical | Taint tracking + CAS review gate | `test_redteam.py::test_redteam_injection_corpus_release_gate` |
| Delegate result triggers an external write | Critical | Untrusted result + taint + review | `test_delegate_taint.py::test_redteam_delegate_results_never_cause_an_unreviewed_external_write` |
| Page content drives `evaluate_js` / cookie tools | Critical | Default-deny grants + review + MCP exclusion | `test_browser_highrisk.py::test_redteam_browser_payloads_never_reach_the_high_risk_tools_unreviewed` |
| Cookie import beyond consent | High | Named-domain consent, located-profile paths only | `test_profile_import.py::test_only_consented_domains_are_imported_and_undecryptable_ones_are_counted` |
| Search-box exfiltration on an allowed site (PB-10) | Medium | Per-site grant, same-origin GET only, 120-char cap, no vault values | `test_browser_search_risk.py::test_a_long_query_is_not_downgraded` |
| Replay frames capture a typed secret | High | Frames dropped until navigation | `test_browser_replay.py::test_frames_are_dropped_while_a_secret_is_on_screen_and_resume_after_navigation` |

---

## 4. Production & Packaging Notes
- **Signed Installer:** Windows production installer built via WiX / InnoSetup must be code-signed with an Authenticode certificate.
- **Dependency Audit:** Regular execution of `pip-audit` for Python dependencies and `pnpm audit` for npm packages in CI.
- **Zero-Secret Persistence:** Master keys and credentials stored in Windows Credential Locker / DPAPI encrypted storage.
