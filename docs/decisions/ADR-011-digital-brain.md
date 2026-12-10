# ADR-011 · Digital Brain v2

Status: PROPOSED 2026-10-07 (user sign-off is task PD-00). Source: `docs/analysis/ANALYSIS-digital-brain-2026-10-07.md`.
Rule: where the user has not answered, the default below applies.

- **D1 Embeddings**: use the Ollama `embed` role (L tier). Vectors carry a `tag` (`model:dim`); the hash embedder stays as offline fallback and for tests. Old rows re-embed lazily on first recall. No cloud embeddings.
- **D2 One brain, one recall**: `memory.py` (user facts) and `memory_cortex.py` (graph + episodes) stay as two tables but get ONE entry point, `brain.recall(query, ...)`, which merges, dedupes and ranks both. Memorizer facts are mirrored into cortex as semantic triples.
- **D3 GraphRAG light**: entity linking over cortex triples + 1-2 hop expansion + ranking by similarity x confidence x recency. No external graph DB; SQLite only.
- **D4 Feedback scope**: explicit signals (thumbs, edit, "that is wrong") on any answer/run are stored with the run id and become procedural memory. No silent behavioural tracking beyond what exists.
- **D5 Executive**: `executive.py` ranks goals, tasks, ideas, mail follow-ups into one queue. It only PROPOSES (cards, brief); anything with a side effect still goes through ToolRegistry + policy + review.
- **D6 Model tiers**: extraction, entity linking, chunk summaries = L; planning, plan critique, decomposition, failure analysis = H1; vision / audio = H2. Every call goes through the usage ledger.
- **D7 Privacy**: memory never leaves the machine except via the existing "share memory with Claude" switch; the sensitive-regex filter (`memory._SENSITIVE`) applies to every new writer (observe, documents, transcripts).
- **D8 Connectors**: each is a gated ToolRegistry tool registered with `probe=` (ADR-008 D5); built only on explicit user request (phase DB8).
- **D9 Honest degrade**: if embeddings, the model or the index are down, recall falls back to hash/keyword and says so in `meta`; never fabricate memory.
