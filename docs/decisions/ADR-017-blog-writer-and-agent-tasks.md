# ADR-017 — Technical Blog Writer & Agent Work Execution in Kai

Status: PROPOSED & ACCEPTED (2026-10-09)

## Context
The user wants to delegate high-leverage knowledge work directly to Kai:
1. Write publication-grade technical blog posts (Tutorial, Deep Dive, Architecture, Postmortem, Benchmark) on Medium/Dev.to standards.
2. Invert the traditional to-do list: Kai is the primary executor for content generation, research, study courses, and coding; human tasks are minimal manual physical tasks synced with Google Tasks.
3. The `technical-blog-writing` skill (`skills/technical-blog-writing/`) specifies an 8-stage specialist pipeline (Orchestrator -> Researcher -> Visual Architect -> Code Engineer -> Image Director -> Blog Writer -> Senior Editor -> Packager).
4. For images and architecture diagrams, provide rich, production-grade copy-pasteable image prompts inside dedicated sections of the blog when direct image generation is constrained.

## Decisions
- **D1 Pipeline Architecture:** The technical blog writer is implemented as a Kai-native skill in `skills/technical-blog-writing/` backed by a durable service in `src/kai/blog/` (`kai.blog`).
- **D2 Execution as Agent Run:** Blog generation runs as a background job via `kai.work`, visible on the Work Board with step progression (Scope -> Research -> Visuals -> Code -> Writing -> Editing -> Artifact).
- **D3 Live Web Grounding:** The Researcher phase uses live web search tools to gather up-to-date state-of-the-art information, API signatures, and production pitfalls rather than stale training data.
- **D4 Model Tiering:**
  - Tier L (Ollama): Topic classification, parameter extraction, and metadata formatting.
  - Tier H1 (Claude CLI / Gemini): Research synthesis, architecture breakdown, production code examples, full narrative drafting, and editorial review.
  - Tier H2 (Gemini / Image API): Image generation if configured, or generation of structured image prompts.
- **D5 Image Handling:** Every blog includes formatted, copy-pasteable Image/Diagram Prompt blocks with visual art direction (subject, lighting, style, aspect ratio) for Banner, HLD Architecture, and Sequence Flow.
- **D6 Review & Delivery:** The completed blog is delivered into Chat as a rich markdown draft accompanied by an Answer Card, and saved to `workspace/blogs/{slug}/README.md` (with optional docx export).
- **D7 One-Brain Integration:** Registered as capability `blog_write` in `src/kai/onebrain/catalog.py` with English and Bengali triggers, classified in `tests/test_one_door.py`.

## Consequences
- Produces deep, well-researched technical content aligned with Medium/architecture blog standards.
- Low local footprint; heavy synthesis leverages Tier H1 with usage metering.
- Guard tests ensure full compliance with Kai's One-Door doctrine.
