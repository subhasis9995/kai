# TASKS — Cognitive Brain & Dual Grounding (P30+)
Protocol: TDD (failing test -> code -> green -> mark [x] -> update PROGRESS.md).

## P30 Dual-Stream Sensory Grounding (Google + DuckDuckGo)
- [x] P30-01 · grounding_google.py · Google Grounding client (Gemini/ADK google_search or Google Search API), typed GroundingResult · test: tests/test_grounding_google.py
- [x] P30-02 · grounding_dual.py · Dual-stream parallel search (DuckDuckGo + Google), source deduplication & Cross-Corroboration scoring · test: tests/test_grounding_dual.py
- [x] P30-03 · ladder.py & tools.py integration · Wire dual grounding into the Answer Ladder with seamless failover and dual badge metadata · test: tests/test_ladder_dual.py
- [x] P30-04 · Settings & UI support · Google API key / Grounding toggle in config, API, and UI ModelsSettings · test: tests/test_grounding_settings.py

## P31 Active Google ADK ReAct Engine
- [x] P31-01 · adk_engine.py · Production ADK LlmAgent adapter over local model/LiteLlm with real tool bindings · test: tests/test_adk_engine.py
- [x] P31-02 · adk_tools.py · Tool suite for ADK (dual_search, fetch_page, memory_recall, sandbox_exec) · test: tests/test_adk_tools.py
- [x] P31-03 · orchestrator & chat integration · Stream ReAct thought/action steps to UI events & SQLite trace · test: tests/test_adk_react_loop.py

## P32 Autonomous Dreaming & Offline Consolidation
- [x] P32-01 · memory_cortex.py · Hippocampal memory architecture (episodic, semantic, procedural) with contradiction detection · test: tests/test_memory_cortex.py
- [x] P32-02 · dream.py · Offline DreamState pipeline (episodic replay, synaptic pruning, counterfactual simulation) · test: tests/test_dream.py
- [x] P32-03 · scheduler & brief integration · Trigger dreaming on idle / night and pipe insights into morning brief · test: tests/test_dream_scheduler.py

## P33 Metacognition & Consciousness Oversight
- [x] P33-01 · metacognition.py · Epistemic uncertainty estimation & pre-output self-critique pass · test: tests/test_metacognition.py
- [x] P33-02 · goal progress alignment · Map tasks to high-level semantic user goals · test: tests/test_goal_alignment.py
