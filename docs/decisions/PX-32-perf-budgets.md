# PX-32 · Expansion perf budgets (offline measurements, 2026-10-06)

Measured by `tests/test_perf_expansion.py` and `tests/test_browser_snapshot_modes.py` (Linux container, headless Chromium,
local fixture site, a fake `claude` script - so these are floors, not user-visible latency).

| Budget | Measured | Ceiling asserted |
|---|---|---|
| Delegate spawn + job bookkeeping (fake CLI, real subprocess, median of 5) | 33 ms round trip vs 22 ms for a bare `python -c pass` start: the delegate adds ~0-10 ms | 5 s |
| Snapshot `tree` vs `full` tokens (7 fixture pages) | 159 vs 332 (-52%), see `PX-22-snapshot-token-measurement.md` | >= 40% saving |
| Replay disk use (fixture page, <= 2 fps JPEG, 800x500 max) | 13 frames / 83 KiB in 7 s = ~0.8 MB per recorded minute (~6 KiB/frame) | 30 MB/min |

Caveats: the fixture pages are tiny and flat, so frames compress far better than real sites (expect tens of KiB per frame,
i.e. a few MB per minute); the real `claude` start-up time and cost are NOT measured here - that needs PX-30 with the real CLI.
Retention (`browser.replay_max_runs` = 20, `browser.replay_max_mb` = 200) bounds the total regardless.
