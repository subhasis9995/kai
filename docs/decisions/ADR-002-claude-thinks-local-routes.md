# ADR-002 Claude thinks, local model routes

Date: 2026-09-24 · Status: accepted · Supersedes parts of ADR-001 · Spec: D10, D11, A-5..A-8

## Decision
- Claude (sonnet-5, low) = Planner (JSON steps tagged heavy/soft), Reviewer (with git diff + test output evidence), Reflector, doc ingest.
- Claude Code = executes `heavy` steps. Local gemma4:12b = executes `soft` steps and writes the final user reply; also the router/queue/status layer.
- Weight is decided at runtime by the planner; missing/invalid -> heavy. If local model is down, Claude covers soft work.

## Why
Local 12B model on a 6 GB GPU (46% offloaded) took minutes per turn and could not judge Claude-written code (nagging review loop, task #1 stuck in Review >10 min).

## Consequences
- Fewer local-model calls -> big latency win; more Claude tokens (accounted per task, budget-checked).
- Local model quality no longer gates correctness.

## Addendum: local model = qwen3:4b (2026-09-24)
gemma4:12b (8.9 GB) spilled 54% to CPU on the 6 GB RTX 3060: ~10 min per soft step. qwen3:4b (3.2 GB) runs 100% on GPU at ~78 tok/s; a summary reply takes seconds. `/no_think` appended for qwen3 to suppress reasoning leakage. Local model only does routing, soft steps and the user reply, so 4B is enough. gemma4:12b and qwen3:14b stay installed (`LOCAL_MODEL` in .env).

## Addendum 2: qwen3:4b-instruct (2026-09-24, chat feature)
qwen3:4b is a *thinking* model. With Ollama 0.34: `think=false` makes it dump reasoning into the reply text (and echo any `/no_think` hint); default thinking keeps reasoning separate but burns 2000+ tokens, so long inputs (search results) hit the output cap and return empty. Switched to `qwen3:4b-instruct` (no thinking mode, 2.5 GB, 100% GPU): route = 7 tokens/~2 s (3/3 correct), chat/answer ~3 s. Also: empty replies are retried, dangling `</think>` is stripped, `num_ctx` 8192.
