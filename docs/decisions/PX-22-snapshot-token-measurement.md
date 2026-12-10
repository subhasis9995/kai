# PX-22 · Snapshot `tree` token measurement (X-B5)

Measured by `tests/test_browser_snapshot_modes.py::test_tree_saves_at_least_40_percent_of_tokens_on_fixture_pages`
(real Chromium, local fixture site; tokens estimated as characters / 4, the repo-wide convention).

| page | full | tree |
|---|---|---|
| `/` | 64 | 24 |
| `/form` | 75 | 46 |
| `/login` | 47 | 26 |
| `/price` | 38 | 15 |
| `/popup` | 43 | 20 |
| `/hover` | 31 | 13 |
| `/frame` | 34 | 15 |
| **total** | **332** | **159** (-52%) |

What `tree` drops: the `SCROLL` header, hrefs and the page text block (use `browser_read` for text). What `diff` does: only
added (+) / removed (-) / changed (~) elements since the previous snapshot of the same tab, full snapshot on navigation.

Caveat: fixture pages are tiny and text-light, so the real-world saving on text-heavy pages is likely higher for `tree`
(text is omitted entirely) but unmeasured; re-run against live sites in PX-31.
