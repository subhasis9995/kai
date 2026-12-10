# Functional & Architecture Plan: Agent-First Work Hub & Technical Blog Writing Skill in Kai

**Status:** PROPOSED FOR REVIEW  
**Author:** Kai Solutions Architecture / Product Master  
**Date:** 2026-10-09  

---

## 1. Executive Summary & Core Paradigm Shift

### 1.1 The Shift: From "Human To-Do List" to "Agent Work Hub"
Traditionally, to-do lists are passive repositories of tasks the *human* must complete. In Kai, this relationship is inverted:
- **Kai is the Primary Executor:** The vast majority of captured items—writing technical blogs, performing deep web research, drafting study courses, writing code/applications, and drafting emails—are assigned to **Kai's brain and hands**.
- **Human as Reviewer & Director:** Kai executes the work durably in the background, tracks progress on the Work Board, and presents the completed draft/artifact to the user for review, feedback, and refinement.
- **Minimal Manual Human Tasks:** Only tasks that genuinely require human physical action (e.g. "pick up laundry", "call bank in person") remain categorized as `user_task` and sync to the user's **Google Tasks** app.

---

## 2. Technical Blog Writing Skill in Kai

### 2.1 The `technical-blog-writing` skill
The `technical-blog-writing` skill specifies an 8-stage pipeline:
1. **Agent 0 (Orchestrator):** Topic classification (Tutorial, Deep Dive, Architecture, Postmortem, Benchmark) & parameter extraction.
2. **Agent 1 (Researcher):** 5-track live web search protocol (SOTA, internals, production pitfalls, benchmarks, code patterns).
3. **Agent 2 (Visual Architect):** High-level architecture and sequence flow visual layouts.
4. **Agent 3 (Code Engineer):** Production-grade, syntax-checked runnable snippets with error handling.
5. **Agent 4 (Image Director):** Hero banner visual concept and style alignment.
6. **Agent 5 (Blog Writer):** Comprehensive Medium-style narrative assembling all outputs.
7. **Agent 6 (Senior Editor):** Quality, conciseness, technical accuracy, and leadership takeaways.
8. **Agent 7 (Packager):** Final export (Markdown / .docx).

### 2.2 Kai Integration Plan: `skills/technical-blog-writing/`
We will implement this directly inside Kai's native skill system:
- **Location:** `skills/technical-blog-writing/SKILL.md` + `skills/technical-blog-writing/meta.json`
- **Capability Registration in OneBrain (`src/kai/onebrain/catalog.py`):**
  - Name: `blog_write`
  - Kind: `AGENT` (runs as a durable background task, visible on the Work Board)
  - Latency: `background`
  - Cost: `external` (Tier H1 Claude CLI / Gemini for high reasoning; Tier L for extraction)
  - Triggers (English + Bengali):
    - `r"\b(?:write|create|draft|generate)\b.{0,20}\b(?:technical blog|blog post|article|medium post)\b"`
    - `r"টেকনিক্যাল ব্লগ|ব্লগ লেখো|আর্টিকেল লেখো"`

### 2.3 Image Handling Strategy (Prompts vs Generation)
Because Google/Cloud image generation APIs can be rate-limited, costly, or unavailable offline:
- **Default / Resilient Mode:** Generate **Production-Grade Image Prompts** embedded directly in the blog draft inside styled callout blocks:
  - **Banner / Hero Image Prompt:** Photorealistic or 3D isometric prompt with lighting, camera angle, and aspect ratio.
  - **HLD Architecture Diagram Prompt:** Precise component breakdown prompt for diagram generators (or clean SVG / Mermaid fallback).
  - **Sequence Flow Prompt:** Step-by-step visual specification.
- **Multimodal Mode (when enabled):** If `H2` (Gemini) image generation is active, Kai automatically renders the images and embeds them into the final artifact; otherwise, the structured prompt block remains for copy-pasting into Midjourney/DALL-E/Imagen.

---

## 3. Unified Work & Mind Hub: Notes, Tasks & Agent Jobs

### 3.1 Task & Note Classification Matrix

| Category | Primary Executor | Target Storage | Google Sync | Action Buttons in Kai |
| :--- | :--- | :--- | :--- | :--- |
| **Agent Task: Blog** | **Kai** (Worker) | Kai DB + Workspace Artifact | Notify on complete | `[View Draft]`, `[Request Revision]`, `[Export Docx]` |
| **Agent Task: Research** | **Kai** (Worker) | Kai DB + Briefing Doc | Notify on complete | `[Read Summary]`, `[Deep Dive]`, `[Turn into Blog]` |
| **Agent Task: Study** | **Kai** (Worker) | `kai.study` (ADR-016) | Notify on complete | `[Open Course /study/:id]`, `[Take Quiz]` |
| **Agent Task: App/Code** | **Kai** (Worker) | Workspace Code Repo | Notify on complete | `[Inspect Code]`, `[Run Tests]` |
| **Agent Task: Email** | **Kai** (Worker) | Gmail Drafts (A-GO2) | Draft created in Gmail | `[Review Draft in Kai]`, `[Send Email]` |
| **Manual User Task** | **User** (Human) | Kai DB + **Google Tasks** | Bidirectional 2-way sync | `[Mark Done]`, `[Delegate to Kai]` |
| **Quick Note / Link** | **Shared Memory** | Kai DB (with tags & URL metadata) | Optional Notes sync | `[Delegate to Kai: Blog/Study/Research]` |

---

## 4. End-to-End User Interaction Flow

### 4.1 Ingestion & Structuring
1. **User inputs raw thought via Chat or Voice Note:**
   - *Example:* "I want to write a technical blog explaining Kafka rebalancing protocols, especially the incremental cooperative assignor with Java code examples."
2. **Local STT & Tier L Extraction:**
   - Faster-Whisper transcribes speech instantly on CPU.
   - Tier L (Ollama) extracts:
     - Topic: *Kafka rebalancing protocols*
     - Format: *Technical Blog (Deep Dive)*
     - Stack: *Java, Apache Kafka*
     - Assigned Executor: `Kai`
3. **Chat Review Card (Human-in-the-Loop):**
   Kai renders an action card in Chat:
   > 📝 **Kai Action Proposal: Write Technical Blog**  
   > **Topic:** Kafka Incremental Cooperative Rebalancing  
   > **Pipeline:** Research (Web) ➔ Architecture Layout ➔ Java Code Samples ➔ Full Draft ➔ Editorial Review  
   > **Estimated Time:** ~2-3 mins (Background Run)  
   > `[🚀 Start Writing Now]` `[✏️ Edit Parameters]` `[Cancel]`

### 4.2 Durable Execution & Work Board Tracking
- When confirmed, Kai spawns a background run via `kai.work`.
- The user sees a live progress bar on the Work Board / Dock:
  `[Step 2/7: Visual Architect generating diagram prompts...]`
- User is free to continue chatting, close the app, or work on other things.

### 4.3 Review & Modification Loop
- When finished, Kai delivers the result into Chat and saves the artifact:
  > 🎉 **Technical Blog Ready: Deep Dive into Kafka Cooperative Rebalancing**  
  > Sourced from 5 live research tracks. Includes production Java consumer config and diagram prompts.  
  > `[Read in Kai Viewer]` `[Open Markdown File]`  
  >  
  > *Need changes? Just say: "Add a section comparing Eager vs Cooperative rebalance latency" or "Make the code snippet use Spring Kafka".*

---

## 5. Google Ecosystem Integration

1. **Google Tasks (Direct 2-way sync):**
   - Retained for **Human Tasks** (`is_agent=False`).
   - When Kai finishes a long-running job, it can optionally add a completion notice to Google Tasks: *"Review Kafka Blog Draft generated by Kai"* so the user sees it on their phone.
2. **Google Keep Limitation & Workaround:**
   - Since Google Keep API is restricted to Google Workspace Enterprise domains, Kai stores all rich notes locally in SQLite + Markdown files.
   - If Google cloud backup is desired, Kai can sync notes to a dedicated Google Tasks list named `@KaiNotes` with the note content stored in the `notes` field.

---

## 6. Phased Implementation Roadmap

### Phase 1: `technical-blog-writing` Skill & OneBrain Capability
- [ ] Port the multi-agent pipeline into `skills/technical-blog-writing/SKILL.md` and `meta.json`.
- [ ] Add capability card `blog_write` in `src/kai/onebrain/catalog.py` with triggers and examples.
- [ ] Add image prompt generator block for diagrams and banner visuals.
- [ ] Wire execution through Kai's background worker (`src/kai/work.py`).

### Phase 2: Agent Task Model (`Kai` vs `User`) & Intent Structuring
- [ ] Enhance prompt parser in `src/kai/onebrain/brain.py` to classify tasks into:
  - `agent_task`: Blog, Research, Study Course, Coding, Email.
  - `user_task`: Manual physical errand / human check.
- [ ] Build Chat Review Card (pre-execution confirmation for agent tasks).

### Phase 3: Actionable Notes & Unified UI Hub
- [ ] Upgrade `/todo` route into a full **Work & Notes Hub**:
  - Filter tabs: `Kai Tasks (In Progress / Review)`, `My Personal Tasks (Google Synced)`, `Notes & Bookmarks`.
  - Action buttons on Notes: `[Turn into Blog]`, `[Start Deep Research]`, `[Create Study Course]`.
- [ ] Connect URL bookmarks to auto-fetch page metadata.
