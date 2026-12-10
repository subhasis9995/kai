# ADR-010 · Chat-intelligence decisions (PI-33)

Status: approved 2026-10-06. Source: `docs/analysis/ANALYSIS-chat-intelligence-2026-10-06.md` (D1-D4, analysis defaults).

- **D1 Typo policy**: always confirm a suspected typo with the user before acting. A confirmed correction is stored as cortex `alias_of`, so the same typo is never asked twice.
- **D2 Resolver source**: ground names with web search (a domain counts only if it appears in the results). When offline (model or search down), ask the user instead of acting on the raw name, and say why.
- **D3 Learning scope**: the memory learner also learns from command arguments (`/browse`, `/search`, ...), not only from plain text.
- **D4 Restart behaviour**: detached turns are not resumed after a server restart. On boot they are marked `interrupted` (PI-31).
