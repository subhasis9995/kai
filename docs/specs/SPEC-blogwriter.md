# SPEC — Technical Blog Writer Track (BW-*) · PBW-Series

Goal: The user asks in chat "Write a technical blog on X" (English or Bengali). Kai classifies the blog type, executes a multi-stage specialist pipeline (live research, architecture & visual layout with copy-pasteable image prompts, verified code examples, full narrative, senior editor review), delivers the finished draft into chat for review, and persists the markdown artifact in `workspace/blogs/{slug}/`.

Tasks: `docs/tasks/TASKS-blogwriter.md`.  
Rationale: `docs/decisions/ADR-017-blog-writer-and-agent-tasks.md`.  
Skill: `skills/technical-blog-writing/`.  
Code: `src/kai/blog/` and `skills/technical-blog-writing/`.

---

## BW-1 Vocabulary & Types
- **Blog Type**: `tutorial` | `deep_dive` | `architecture` | `postmortem` | `benchmark`.
- **Audience**: `engineers` | `architects` | `tech_leads` | `all`.
- **Visual Asset**: Structured prompt for image generation (Hero Banner, HLD Architecture, Sequence Flow).
- **Status Lifecycle**: `scoping` -> `researching` -> `visuals` -> `coding` -> `writing` -> `editing` -> `ready` | `failed`.

---

## BW-2 Data & Storage (`kai.blog.store`)
SQLite table `blog_post`:
- `id` TEXT PRIMARY KEY (e.g. `blog_abc123`)
- `session` TEXT NOT NULL
- `slug` TEXT NOT NULL
- `title` TEXT NOT NULL
- `topic` TEXT NOT NULL
- `blog_type` TEXT NOT NULL
- `stack` TEXT NOT NULL DEFAULT ''
- `audience` TEXT NOT NULL DEFAULT 'engineers'
- `status` TEXT NOT NULL DEFAULT 'scoping'
- `research_summary` TEXT NOT NULL DEFAULT ''
- `visual_prompts` TEXT NOT NULL DEFAULT '{}' -- JSON {banner, hld, sequence}
- `code_snippets` TEXT NOT NULL DEFAULT '[]' -- JSON array
- `draft_markdown` TEXT NOT NULL DEFAULT ''
- `final_markdown` TEXT NOT NULL DEFAULT ''
- `cost` REAL NOT NULL DEFAULT 0.0
- `error` TEXT NOT NULL DEFAULT ''
- `created_at` TEXT NOT NULL
- `updated_at` TEXT NOT NULL

Guard: `tests/test_work.py` classification updated for `blog_post`.

---

## BW-3 Pipeline (`kai.blog.service`)
1. **Scope & Classify (Tier L / H1):**
   - Extract topic, blog type, stack, audience, use case, slug.
2. **Live Research (Web Tools + H1):**
   - 3-5 search queries covering current state of the art, architecture internals, production pitfalls, and benchmarks.
   - Extract key facts with source URLs.
3. **Visual Architect (H1):**
   - Formulate 3 rich image prompts:
     - Hero Banner Prompt (16:9, artistic direction, lighting, subject).
     - HLD Architecture Prompt (isometric or clean box diagram).
     - Sequence Flow Prompt (request lifecycle / event flow).
4. **Code Engineer (H1):**
   - Production-grade code examples with error handling and best practices in the target stack.
5. **Blog Writer (H1):**
   - Assemble full Medium-length narrative following structured headings, including visual prompt callouts and code blocks.
6. **Senior Editor (H1):**
   - Critique and polish for conciseness, technical rigor, actionable takeaways, and SEO title/tags.
7. **Packaging & Delivery:**
   - Save to `workspace/blogs/{slug}/README.md`.
   - Post completion notification and preview card in chat.

---

## BW-4 Skill Playbook (`skills/technical-blog-writing/`)
- Contains `SKILL.md` (front matter with `name`, `description`, `when_to_use`, `examples`, `tools: web_search, read_page`).
- `meta.json` with active status.

---

## BW-5 One-Brain Integration
- Capability card `blog_write` in `src/kai/onebrain/catalog.py`:
  - `kind: AGENT`, `latency: background`, `cost: external`.
  - Triggers (English + Bengali) for blog authoring.
  - Examples for lexical and semantic matching.
- Slash hint: `/blog <topic>`.
- Registered in `tests/test_one_door.py` and evaluated in `tests/test_blog_routing.py`.
