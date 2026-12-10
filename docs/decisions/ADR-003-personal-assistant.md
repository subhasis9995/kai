# ADR-003 Personal assistant direction (2026-09-25)

Decision: build order P16 usage ledger -> P17 profile -> P18 answer ladder -> P19 cards+scheduler+briefing -> P20 desktop+autostart -> P21 voice -> P22 memory+idle brain -> P23 UI redo.

Why:
- Metering first: no new external call before it is counted (user requirement).
- Ladder fixes "cannot answer": chat had a single 4B router as gatekeeper, no search/escalation loop; ADK manager exists but is unused in chat; Claude only used by the task planner.
- Cards + briefing = daily value. Shell/voice wrap it. Memory and UI polish depend on data flowing.

Findings:
- ADK `google_search` is Gemini-only, useless with Ollama/llama.cpp -> own tool functions (ddgs, no key).
- 6 GB VRAM: whisper on CPU, one local LLM engine at a time.

User constraints: languages English + Bengali (no Hindi); Claude via CLI subscription; track tokens for Claude, all external providers and local; city set in Settings.

Cross-link: See `docs/decisions/ADR-025-unified-experience.md` for the unified experience & autonomous co-worker architecture (E-*, PE-Series).
