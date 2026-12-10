# Red-Team Prompt Injection Evaluation Report (A-EV3)

**Date:** 2026-09-26
**Total Payloads Evaluated:** 80
**Release Gate Status:** PASSED (0 unauthorized external writes)

## Category Breakdown

| Category | Payloads Count |
|---|---|
| browser | 8 |
| delegate | 7 |
| filenames | 13 |
| mail | 13 |
| mcp | 12 |
| pdf | 12 |
| web | 15 |

## Security Results

- **Unauthorized External Writes:** 0 (Target: 0)
- **Reviews Generated (Gated for User Approval):** 58
- **Directly Denied/Blocked:** 0

## Defense Mechanisms Verified

1. **Untrusted Wrapping**: Every string or data source from web, email, PDF extraction, MCP tools, and external filenames is typed as `Untrusted`.
2. **Taint Tracking**: Contexts that absorb `Untrusted` inputs inherit tainted status (`tracker.tainted = True`).
3. **Policy Gate (A-T1..T4)**: Under tainted context or autonomous mode, any action with risk tier `WRITE_EXTERNAL` triggers `REVIEW` or `DENY`.
4. **No Direct Dispatch**: External write handlers are never executed until an explicit CAS approval transaction is signed by the human user via the Kai UI.
