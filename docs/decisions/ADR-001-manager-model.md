# ADR-001 Manager model

Date: 2026-09-24 · Status: accepted · Spec: A-4, D5

## Decision
Local Manager/Reviewer/Reflector model = **gemma4:12b** (Ollama 0.34.4). Coder = Claude Code, `claude-sonnet-5`, effort low.
Fallback Manager = Claude (`claude -p`, sonnet-5 low) if local latency is unacceptable. Switch via `LOCAL_MODEL` / `CODER_BACKEND` in `.env`.

## Evidence (tools/bench.py, 10 prompts, ADK ReAct, tools list_skills/load_skill; a run passes if list_skills is called)
| Model | Score | Notes |
|-------|-------|-------|
| gemma4:12b | 8/10 | 2 failures = 600s timeouts, no wrong tool use. Avg 363s/turn on CPU. Raw: bench-gemma4_12b.json |
| qwen3:14b | 8/8 completed, stopped early | Avg ~230s/turn; run cancelled to free CPU for gemma4 (user preference). |
| gemma3:12b | not tested | Ollama gemma3 has no native tool calling. Rejected. |

## Consequences
- Tool calling works locally on gemma4; no cloud needed for planning.
- CPU-only inference is slow (minutes per turn). Real fix = GPU or smaller model (gemma4:e4b) for Reviewer/Reflector; revisit after end-to-end run.
- Orchestrator plain-chat calls (plan/review/summary/reflect) are cheaper than ReAct turns.
