# Kai — Architecture

Current architecture of the application, written from the code in `src/kai`, `ui/`, `src-tauri/`, `prompts/` and `skills/`.
Last reviewed: 2026-12-03. Decisions behind it are in `docs/decisions/` (ADRs), requirements in `docs/specs/`, the work log in `docs/tasks/PROGRESS.md`.

| Part | Size |
|---|---|
| Python backend `src/kai` | 175 top-level modules, 17 sub-packages, about 64k lines |
| React UI `ui/src` | 253 files, 21 feature folders, 29 route pages |
| Desktop shell `src-tauri` | Rust (Tauri 2): `lib.rs`, `supervisor.rs`, `api.rs`, `events.rs` |
| Prompts and skills | 75 prompt files in `prompts/`, 20 skills in `skills/` |
| Tests | 424 Python test files (4431 tests, 8 skipped, 8 live tests deselected), 366 UI tests, Playwright specs in `ui/e2e` |

## 1. What it is

Kai is a **local-first personal AI co-worker for Windows**. A Tauri desktop shell hosts a React UI and supervises a Python (FastAPI + asyncio) backend.
The backend has one "brain" that answers chat, runs tools (mail, calendar, browser, desktop, files, shell, documents, finance, stocks), runs long jobs
(study courses, deep research, technical blogs, app builds, stock reviews, Claude Code delegation), remembers, learns, and shows everything it does.

| Pillar | Mechanism |
|---|---|
| Local first, escalate on evidence | three model tiers L / H1 / H2 (ADR-008 D1) |
| Every side effect gated | `ToolRegistry` → `Executor` → deterministic `policy.decide` (ADR-006) |
| One brain | `onebrain/` is the single door for every origin (ADR-015); `cognition.py` is its tool-loop executor (ADR-008 D2) |
| Learn from every run | `journey` table, then capability priors, lessons, similar-request context, skill proposals |
| Cards, not walls of text | every reply becomes an answer card from a trusted block catalog; sources are numbered chips (ADR-013) |
| Honest capabilities | `register(probe=...)`: a tool exists only if it can really run (ADR-008 D5) |
| Untrusted content never instructs | taint tracking: web, mail, PDF and MCP output cannot add steps or authorise writes |
| Long work is durable and visible | `agent_run` and job tables, one work board (`work.py`), resumable after a crash |
| Every model call is metered | one `GatewayLLM`, usage ledger, budgets, circuit breakers |
| Async all the way | `aio.py` is the only sanctioned place for threads and blocking calls (ADR-007) |

## 2. System context

```mermaid
flowchart LR
  U([User]) --> TAURI
  subgraph DESK["Windows desktop"]
    TAURI["Tauri shell (Rust)<br/>supervisor: restart, back-off, health"] --> UI["React UI (ui/)<br/>Chat · Today · Mail · Threads · Study · Research · Blog · Build · Browser · Computer ..."]
    TAURI -->|spawns + watches| API["Kai backend<br/>FastAPI + asyncio (Python)"]
    UI <-->|HTTP + NDJSON + SSE<br/>token + Origin guard| API
  end
  CH["Channels: Telegram, WhatsApp, Email"] --> API
  EXT["External MCP clients<br/>(Claude Code / Desktop)"] <-->|loopback JSON-RPC /api/mcp| API
  API --> L["L: Ollama / llama.cpp local models"]
  API --> H1["H1: Claude CLI"]
  API --> H2["H2: Gemini CLI / API"]
  API --> WEB["Web: DuckDuckGo, Screener, Yahoo, RSS, arXiv, HN"]
  API --> G["Google: Gmail, Calendar, Tasks (OAuth) / IMAP"]
  API --> SYS["Playwright browser · Windows UIA desktop · host hands · sandbox · Claude Code delegate"]
  API --> DB[("SQLite WAL + vault.json")]
```

The shell passes `KAI_HOME`, `KAI_TOKEN` and `KAI_APP_EXE` to the backend; the backend serves the built UI at `/app` with a strict CSP (`spa.py`).

## 3. Layered component view

```mermaid
flowchart TB
  subgraph PRES["Presentation"]
    UI2["React routes + features<br/>chat, work dock, answer cards"]
    SPA["spa.py: ui/dist at /app, strict CSP"]
  end
  subgraph API["API layer (webapp.py assembles 40+ routers)"]
    R1["chat_api · threads_api · runs_api · work"]
    R2["hands_api: reviews, receipts, kill switch"]
    R3["models_api · obs_api · memory_api · cards_api · google / finance / documents / browser / study / research / blog / build APIs"]
    SEC["security.py: per-run token, Origin check"]
    EV["events.py: EventBus + SSE"]
  end
  subgraph CHAT["Chat engine (chat.py + mixins)"]
    ROUTE["_chat_routing: resolvers, slash hints"]
    UND["understand.py"]
    AGT["_chat_agent"]
    ANS["_chat_answer: ladder, stream, present"]
    CTXH["chat_context: history budget, working memory"]
    PRZ["presenter + answer_view: block cards, cited chips"]
    TR["turn_runner: detached turns"]
  end
  subgraph OB["onebrain/ - the one door (ADR-015)"]
    REQ["request: Request + slash hints"]
    CATL["catalog: capability cards (tools, MCP, skills, agents)"]
    SELR["selector: hints, triggers en/bn, priors"]
    OBR["brain: decide, handle, think (BrainLLM)"]
    CTXB["context: ContextBuilder"]
    JRN["journey: store, priors, lessons, skill proposals"]
    EXPL["explorer: fresh signals to ideas"]
  end
  subgraph BRAIN["Executors under the brain"]
    COG["cognition.Cognition"]
    DEC["decompose + planner + tree_exec"]
    LAD["ladder: local, web, Claude"]
    FRESH["freshness"]
    RUN["agent_runner + agent_steps + agent_scope"]
  end
  subgraph HANDS["Hands: gated execution"]
    REG["ToolRegistry"]
    POL["policy.decide"]
    EXE["Executor"]
    TNT["taint"]
    REV["reviews · receipts · grants · vault · killswitch · audit"]
  end
  subgraph CAP["Capability adapters"]
    BR["browser/ (Playwright)"]
    DK["desktop/ (UIA, image generation)"]
    HOST["host/ (PC queries, shell, files)"]
    GO["google/ (Gmail, Calendar, Tasks, IMAP, mail store)"]
    SB["sandbox/ · mcp/ · documents/ · finance/"]
    DLG["delegate (Claude Code CLI)"]
  end
  subgraph VERT["Durable verticals"]
    THR["threads/ (notes + goals)"]
    NOT["notes/ (capture hub)"]
    STU["study/"]
    RES["research/"]
    BLG["blog/"]
    BLD["build/ (BMAD app builds)"]
    STK["stockreview/"]
  end
  subgraph MEM["Memory and learning"]
    MS["memory: user facts"]
    CX["memory_cortex: episodic, semantic, procedural graph"]
    BRN["brain: hybrid recall (vectors + FTS5)"]
    ENT["entities · docrag · workmem"]
    FB["feedback · outcomes · preferences · dream"]
  end
  subgraph AUTO["Autonomy and background"]
    SCH["scheduler: daily jobs"]
    WRK["worker + orchestrator: tasks"]
    AU["automation: routines, watches, goals, todo, ideas, inbox"]
    PRO["proactive · idle · executive"]
    WB["work.py: one work board over all long jobs"]
  end
  subgraph LLMG["Model access"]
    GW["GatewayLLM: route, retry, breaker, cache, budget"]
    MC["model_config: role to provider and model"]
    PRV["providers: Ollama, OpenAI-compatible, llama.cpp, Claude, Gemini"]
    USE["usage ledger + budgets"]
  end
  DB[("SQLite")]
  PRES --> API --> CHAT --> OB
  OB --> BRAIN
  OB --> MEM
  OB --> GW
  BRAIN --> HANDS --> CAP
  HANDS --> VERT
  BRAIN --> MEM
  BRAIN --> GW
  AUTO -->|"BrainLLM / Brain.think"| OB
  AUTO --> HANDS
  VERT --> GW
  WB -. reads .-> DB
  GW --> MC --> PRV
  GW --> USE
  MEM --> DB
  HANDS --> DB
  AUTO --> DB
  VERT --> DB
  EV -. push .-> PRES
```

Composition roots: `services.get_services(cfg, store)` builds one set of services per Store (audit, ledger, LLM gateway, notifier, memory, cards, scheduler, hands, browser,
google, delegate, `onebrain`, `journeys`, `explorer`, threads, mail sync, study, research, blog, build ...). `webapp.build_web` wires the `ChatEngine`, gives `BrainLLM` to the router
and plan roles, mounts every router, and starts the background loops.

## 4. Request flow: one brain (ADR-015)

Every origin goes through `kai/onebrain/`: chat (plain or slash), UI buttons, routines, schedules, the task path. Slash commands are hints, not routes.

```mermaid
flowchart TD
  subgraph IN["Origins"]
    CHAT["chat text"] --- SL["/stock /mail /browse /thread ... = hints"] --- BG["brief, AI news, routines, dream, goal plans, tasks"]
  end
  CHAT --> RES["perceive resolvers: pending answer, card follow-up, task-bound chat, attachment, open page, task question, unsure site"]
  SL --> REQ
  RES --> REQ["Request(origin, actor, hints, mode)"]
  REQ --> SEL["select: CapabilityCatalog (tools + MCP + skills + agents, health) then Selector (hints, triggers en/bn, words, priors)"]
  SEL --> UND["understand (L): standalone query, intent, live, size, use = the model's pick from the shortlist"]
  UND --> PLAN["plan (always): rule-based one-node plan or model task tree + playbook of a picked skill"]
  PLAN --> SH{shape}
  SH -->|reply / ladder| A1["direct answer / answer ladder"]
  SH -->|loop| A2["Cognition tool loop over the selected tools"]
  SH -->|decompose / think| A3["Decomposer: tree, parallel nodes, synthesis"]
  SH -->|agent| A4["durable runs: stock review, browser, desktop, study, research, blog, build"]
  SH -->|card / task_status / proposal / admin| A5["cards, DB answers, task proposal, skill admin"]
  A1 & A2 & A3 & A4 & A5 --> PRES["present: answer cards"]
  PRES --> LEARN["learn: journey row, reflection lessons, capability priors, similar-request context, skill proposals"]
  BG --> THINK["Brain.think (BrainLLM): one-node compose plan + context + journey"]
  THINK --> LEARN
  LEARN -. priors + lessons .-> SEL
  LEARN -. similar journeys .-> UND
```

### 4.1 `onebrain/` package

| Module | Role |
|---|---|
| `request.py` | `Request(origin, actor, hints, mode)`; one slash-to-hint table (`/stock X` = request "X" with `stock_analysis` pinned) |
| `catalog.py` | `Capability` cards for registry tools, MCP tools, skills (`skills/*/SKILL.md`) and agents (browser, desktop, delegate, stock review, study, research, blog, build); en+bn weighted triggers; health from tool probes |
| `selector.py` | scores healthy capabilities: pinned hint, trigger match, IDF word overlap, priors, optional embeddings; unhealthy ones give an honest "can't do that here: reason" |
| `brain.py` | `decide()` (pure: shape, capability, tools, plan tree, playbook), `handle()` (runs executors, writes the journey), `think()` / `BrainLLM` (door for background callers) |
| `context.py` | `ContextBuilder` gives a `ContextPack` (date, profile, memory, goals, journeys, thread lines); each source is best-effort |
| `journey.py` | `JourneyStore`: one row per run joined to feedback; capability priors, lessons, similar-request context, skill proposals |
| `explorer.py` | idea explorer: lenses, fresh signals, novelty against the user's past, citation and number guards |
| `routing_eval.py` | scores the golden routing sets (`tests/golden/*.jsonl`, plain vs slash, en/bn) |

Guards: `tests/test_one_door.py` (an AST scan: every model or tool caller is classified, no bypasses), `tests/test_routing_golden.py`, `tests/test_catalog_coverage.py`
(builds the production services; a user-facing tool needs a catalog card or a `LOOP_ONLY` entry). A new capability means a catalog card plus golden routing rows.

## 5. Agentic architecture

### 5.1 Model tiers (ADR-008 D1)

```mermaid
flowchart LR
  L["L: local Ollama / llama.cpp<br/>classify, extract, summarise, embed, first tool-call try"]
  H1["H1: Claude CLI<br/>plan, review, reflect, code, long-horizon tool reasoning"]
  H2["H2: Gemini CLI / API<br/>vision, image generation, grounded search, H1 failover"]
  L -->|"bad JSON twice, low confidence, failed loop, think harder"| H1
  H1 -->|"ProviderDown / BudgetStop"| H2
  MOD["Modality (pixels)"] --> H2
```

`TieredModel` (`cognition.py`) is a one-way latch L → H1 → H2. `GatewayLLM` records every call (tier, model, tokens, cost), enforces caps on external tiers only, and has a circuit
breaker per provider and an LRU cache. Roles (router, chat, search, task_qa, soft_step, agent_step, vision, summary, embeddings) resolve to a provider and model at call time from
settings (`model_config.ROLES`), so a model change needs no restart. CLI prompts go through stdin, not argv (Windows 32k limit).

### 5.2 Cognition loop and durable agent steps

`Cognition` is the one entry point for agentic reasoning. Its single runner, `runner="loop"`, is `AgentLoop` + `LLMActionModel` (a ReAct loop with JSON tool calls, or native tool calls when the local model supports them),
with pause and resume at a review. Every call goes through the `Executor`.

```mermaid
sequenceDiagram
  participant C as Cognition
  participant CTX as assemble_context
  participant M as TieredModel
  participant X as Executor
  participant P as policy.decide
  participant T as Tool
  C->>CTX: profile + memory + cortex + goals + date anchor
  loop up to max_steps
    C->>M: next(goal, history, tools)
    M-->>C: Act(tool, args) or Final
    C->>X: execute(tool, args, ctx, tracker)
    X->>P: decide(tool, ctx)
    alt allow
      X->>T: handler()
      T-->>X: value (Untrusted output taints the run)
      X-->>C: observation (receipt + audit)
    else review
      X-->>C: review_id, run status awaiting_review, approval card
    else deny
      X-->>C: reason
    end
  end
  C->>C: finalize: freshness check, critic gate, confidence retry
  C->>C: record_outcome, procedural memory
```

Runtime pieces around the loop:

| Piece | Module | What it does |
|---|---|---|
| Circuit breaker | `agent_loop.py` | stops on the same action repeated, on A-B-A-B oscillation and on repeated failure, with no extra model call |
| Event-sourced steps | `agent_steps.py`, `agent_runner.py` | append-only `agent_steps` table; a run paused for approval resumes from its steps, also after a crash |
| Scoped agents | `agent_scope.py` | a micro-agent gets only the tools its scope allows; the executor enforces it |
| Context compaction | `tool_cache.py`, `context_compactor.py` | old tool output is evicted to pointers; rolling compaction keeps the stable system prefix intact |
| Barriers | `orchestrator_barrier.py`, `scratchpad.py` | fork-join sub-agents with isolated scratchpads and completion barriers |
| Skills | `skills.py` | `SKILL.md` playbooks with triggers, examples and `negative_phrases` that suppress wrong matches |

Guards in finalize: `freshness` forces a real fetch for live or recent questions, the critic reviews but never authors the answer, stale-date text is dropped, and there is one confidence retry.

### 5.3 Decomposition ("thinker", ADR-014)

```mermaid
flowchart LR
  Q["standalone query"] --> G{"should_plan / understanding.multi"}
  G -->|yes| PL["planner.plan, a Tree<br/>(L, 2 tries, escalate to H1 once)"]
  PL --> TE["tree_exec.TreeRunner<br/>parallel ready nodes; caps: 8 nodes, depth 2, 150 s"]
  TE --> LEAF["lookup / resolve: bounded AgentLoop (web_search, read_page, READ tools)"]
  TE --> CMP["compare / compute: tool-less model call"]
  LEAF -->|resolve adds children| TE
  TE --> SYN["synthesize (L; H1 for a big tree or a failed gate)"]
  SYN --> GATE["completeness gate"] --> ANS["cited answer, 'not found' kept honest"]
  PL -->|no usable tree| NOPLAN["_noplan: Cognition loop"]
```

Plans use READ tools only; writes become a prepared `Tree.action` that needs approval. At most two Claude calls per answer. Empty nodes are marked, never invented.

### 5.4 Agents and workers

| Agent | Where | Scope |
|---|---|---|
| Cognition (chat brain) | `cognition.py` | the full registry, READ to WRITE, under policy |
| Role sub-agents (researcher, coder, reviewer) | `roles.py` | scoped registry and scoped policy |
| Browser agent | `browser/agent.py` | observe, act, verify; tiered L to H1; about 30 browser tools; per-domain grants; progress detector; replay |
| Desktop agent | `desktop/` | Windows UI Automation hands; own grants and durable runs |
| Host hands | `host/` | `host_query`, `host_shell` (per-command risk classifier), `host_fs_*`; off switch `computer.host_access` (ADR-021) |
| Claude Code delegate | `delegate.py`, `delegate_router.py` | the user's `claude` CLI in allow-listed folders, plan mode by default, per-job USD cap, process-tree kill |
| Task orchestrator | `orchestrator.py`, `worker.py` | plan, checkpointed execute, review (bounded fix loop), reply, reflect; resumable |
| Coder | `coder.py` | claude or gemini CLI in a scratch git workspace, one branch per task |
| Goal planner | `goal_planner.py`, `planning.py` | H1 splits a goal into a proposal the user approves; plan critic, at most one revision |
| Routines and watches | `automation/` | scheduled agent runs with actor `routine` and stricter autonomy |

### 5.5 Safety and governance

```mermaid
flowchart LR
  A["Agent / MCP client / routine"] --> E["Executor.execute"]
  E --> K{"kill switch paused?"}
  K -->|yes and risk above READ| DENY
  E --> PD["policy.decide (pure, no LLM)"]
  PD -->|allow| RUN["handler + receipt + undo handle"]
  PD -->|review| RV["stored Review, UI approval, re-execute"]
  PD -->|deny| DENY["error"]
  RUN --> TNT["Untrusted output, TaintTracker, later writes need review"]
  RUN --> AUD["append-only audit (names and sizes, no argument values)"]
  VAULT["vault: secrets as handles, scrubbed from output"] -.-> E
  GR["grants: per-domain read / interact / login / script / cookies"] -.-> PD
```

Risk ladder: `READ < WRITE_LOCAL < WRITE_EXTERNAL < DESTRUCTIVE < FINANCIAL < CREDENTIAL`. External writes are always reviewed, destructive ones reviewed or denied, financial and
credential actions are never autonomous. A tainted context raises the review level. The autonomy setting is `ask_always | ask_external | trusted_routines`. Threat model: `docs/security/THREAT-MODEL.md`,
red-team corpus and report: `docs/eval/`. The local sandbox runs untrusted code in a Windows AppContainer + Job Object with no network (`sandbox/`).

### 5.6 Answer presentation, freshness and work tracking

- **Answer cards** (`presenter.py`, `answer_view.py`, `diagram_svg.py`, ADR-013): reply text becomes validated blocks (headline, key points, table, chart, stats, steps, compare, list, callout, code, diagram, follow-ups). Sources go to `meta.sources` and show as numbered chips; a source without a URL is never emitted. The UI has its own React renderer.
- **Freshness** (`freshness.py`): live or recent questions force a real fetch; stale-year and reviewer-prose guards; `market_quote` tool (Yahoo, NSE first).
- **Work board** (`work.py`, `docs/specs/SPEC-work.md`): one shape over agent runs, tasks, delegate jobs, stock reviews, study courses, research reports, blog posts and builds. It feeds the dock, the Today strip and the chat card. A guard test fails if a new table with a `status` column is not classified.

## 6. Memory and learning

```mermaid
flowchart LR
  OBS["observe(): mail, chat, browser result, file, transcript"] --> ENT["entities (person, org, project, place, date)"]
  OBS --> CX["memory_cortex: episodic, semantic triples, procedural"]
  OBS --> MS["memory: user facts + embeddings"]
  DOC["docrag: PDFs, attachments, mail chunks (about 500 tokens)"] --> RECALL
  CX --> RECALL["brain.recall: vectors + FTS5, rank bonus for exact words, dedupe cos 0.9, graph hops up to 2, half-life decay"]
  MS --> RECALL
  RECALL --> CTX["Cognition context"]
  FBK["feedback: thumbs, wrong, edit"] --> PREF["preferences, proposals"]
  OUT["outcomes: per-tool procedural rows"] --> CX
  DREAM["dream: offline consolidation, entity merge, relation inference"] --> CX
  WM["workmem: per-run scratchpad"] --> CTX
  STY["style profile"] --> CTX
  JR["journeys: priors, lessons, similar requests"] --> CTX
  JR -. capability priors .-> SEL["onebrain selector"]
```

Recall is hybrid: cosine over a cached vector matrix and BM25 over SQLite FTS5 (`recall_index.py`). The gate score decides what is shown; an exact name or rare word only changes the order.
A recall gate skips greetings and config questions. Chat working memory is written only through `Store.patch_session_state`; history is budgeted in `chat_context.py`.
Learning never changes model weights: it writes memory rows, skills (`skills/*/SKILL.md`, approval-gated), lessons and preference proposals, then retrieves them.

## 7. Durable verticals

Each is a durable, chat-owned job with pause, resume and stop, shown on the work board and on its own page.

| Vertical | Code | What it does |
|---|---|---|
| Threads (`/thread`, ADR-022) | `threads/` | notes and goals are one object, the Thread: stage (captured, shaped, pursued), state (open, parked, resolved), hash-chained timeline, many chats per thread. Tools `thread_*`; mandate, triage, proposals, daily brief |
| Notes hub | `notes/`, `google/tasks.py` | quick capture (thought, voice, URL), structured notes, two-way Google Tasks sync, one-click promotion to an agent run |
| Mail | `google/` | local store (`mail_sync` cursor, `mail_msg`, `mail_triage`, `mail_vec`, FTS); incremental sync (Gmail historyId, IMAP UID); one query grammar (`from:`, `subject:`, `after:`, `about:`) for UI and agent; three-tier filter; retention |
| Study courses (`/study`) | `study/` | scope, research, curriculum, lesson-by-lesson blocks, diagrams, code, pictures, quiz and cards; the open lesson is chat context |
| Deep research (`/research`) | `research/` | plan, evidence, cited sections, report; plan approval, ask and go-deeper follow-ups |
| Technical blog (`/blog`) | `blog/` | scope, live research, visuals, code, narrative, senior editor review, artifact |
| App builds (`/build`, ADR-024) | `build/` | BMAD flow: brief, PRD, architecture, stories, build, verify, deliver; human gates; bounded loops and budget caps |
| Stock review (`/stock`) | `stockreview/` | Screener and Yahoo numbers, dated news, one gateway model call, rule-based BUY/HOLD/SELL |
| Documents and finance | `documents/`, `finance/` | PDF forms and OCR, parsing, CSV import, categorisation, budgets |

## 8. Autonomy, background and observability

- **scheduler**: deterministic daily jobs persisted in `job` (no model decides timing; back-off, `on_giveup`). Jobs built on it: morning brief, AI news digest, idea explorer, idle brain, style distillation, dream, backups, watches, routines, mail retention.
- **proactive / executive**: a few triggers (due to-dos, mail follow-ups); `executive` ranks what to do next across goals, tasks, ideas and mail.
- **runs**: the generic `agent_run` table (`RunStore`) with resumable statuses (`awaiting_review`, `needs_user`, `paused`, `stalled`, `max_steps`); `turn_runner` detaches chat turns so navigating away does not kill them.
- **events**: `EventBus` pushes job state, notifications, resident models and task progress over SSE `/api/events`.
- **resilience**: `recovery.py` crash matrix; the Tauri `supervisor` restarts the server (back-off 1 to 30 s, at most 5 restarts in 5 minutes, health probe 45 s).
- **observability**: JSON logs with a correlation id and secret redaction, usage meter and budgets, audit viewer, capability health API.

## 9. Async runtime (ADR-007)

The backend is asyncio end to end. `aio.py` provides `run_blocking` (bounded executor for sync-only libraries), `run_process`, `TaskSupervisor`, `periodic`, `retry`, `gather_bounded`.
`net.py` wraps HTTP, `runtime.py` and `log.py` give the loop and async logging. `@aio.dual` is a temporary bridge so a sync caller can still call an async method; the count is held down
by `tests/test_debt_ratchet.py`. Ruff bans `time.sleep`, `subprocess.*`, raw `threading`, `ThreadPoolExecutor`, `requests` and `sqlite3.connect` outside these helpers
(`tests/test_lint_gate.py`). Rules: `docs/specs/ASYNC-STANDARDS.md`.

## 10. Data model (SQLite, WAL)

| Domain | Tables |
|---|---|
| Runs and tasks | `task`, `trace_step`, `checkpoint`, `plan_step`, `agent_run`, `agent_steps`, `delegate_job`, `routine_run`, `job`, `journey`, `tool_cache`, `orchestrator_barrier`, `work_dismissed` |
| Chat | `chat_session`, `chat_message`, `attachment`, `attachment_chunk` |
| Memory | `memory`, `cortex_memory`, `cortex_entity`, `cortex_entity_alias`, `episode_entity`, `doc_index`, `doc_chunk`, `thought`, `dream_journal`, `dream_reject`, `dream_replayed`, `lesson`, `skill` |
| Learning | `feedback`, `brain_feedback`, `brain_eval`, `pref_proposal`, `explore_seen` |
| Governance | `review`, `receipt`, `grant_`, `desktop_grant_`, `approval`, `audit`, `usage`, `setting` |
| Threads and notes | `thread`, `thread_entry`, `thread_conversation`, `thread_proposal`, `note`, `goal`, `goal_milestone`, `goal_criterion`, `goal_link`, `goal_ask`, `goal_proposal`, `todo`, `idea` |
| Mail | `google_account`, `google_oauth_state`, `mail_sync`, `mail_msg`, `mail_triage`, `mail_vec`, `outbox` |
| Verticals | `study_course`, `study_module`, `study_lesson`, `study_asset`, `study_card`, `study_quiz`, `study_note`, `study_source`, `study_progress`, `study_event`, `research_report`, `research_note`, `research_source`, `blog_post`, `stock_review` |
| Product | `card`, `inbox`, `watch`, `watch_obs`, `routine`, `auto_event`, `auto_event_done`, `observed`, `document`, `pdf_job`, `fin_budget`, `fin_import`, `fin_merchant`, `fin_txn`, `computer_cmd`, `recipe` |

## 11. UI and desktop shell

- **UI** (`ui/`): React + TanStack Router and Query, Vite, Vitest, Playwright. Routes: Chat, Today, Inbox, Mail, Calendar, Threads, Notes, Goals, Tasks, Todo, Study and StudyCourse, Research, Blog, Build, Browser, Computer, Documents, Reviews, Activity (with Usage), Apps, Library, Memory, Routines, Watches, Search, Archive, Welcome and Settings.
- **Settings**: You, AI models, Voice, Brain and memory, Connections, Permissions, plus More (Study, Claude Code, Backups). One local model is chosen with `PUT /api/models/default-local`; the answer layout is automatic.
- **Design system**: tokens with `data-theme`, `Page`, `Skeleton`, `Empty` and `Menu` primitives, a calm shell, the Today command centre. Types are generated from the backend (`tools/gen_types.py` writes `ui/src/api/schema.ts`; `tests/test_contract.py` fails if it is stale).
- **Shell** (`src-tauri/`): Tauri 2; `supervisor.rs` starts and restarts the Python server, `api.rs` and `events.rs` proxy calls and events, `lib.rs` sets the environment (`KAI_HOME`, `KAI_TOKEN`, `KAI_APP_EXE`).

## 12. Deployment and configuration

```mermaid
flowchart LR
  subgraph PC["User PC (Windows)"]
    EXE["Tauri .exe"] --> PY["Python server + worker (PyInstaller)"]
    PY --> OLL["Ollama / llama-server (one model at a time, VRAM-aware)"]
    PY --> CLI["claude / gemini CLIs"]
    PY --> PW["Playwright Chromium"]
    PY --> FS[("data/ · models/ · vault.json · SQLite")]
  end
```

Fresh checkout: `setup.cmd` or `scripts/setup.sh` (`--dry-run` first), code in `src/kai/setup.py`, guide `docs/guides/setup.md`. Python 3.11+ with `uv`; the venv is `.venv`. Secrets live in `.env` (gitignored; `.env.example` lists the keys).
`fit.py` and `hardware.py` check whether a model runs well on the local GPU and RAM; the single-resident-model policy unloads every other model first.

## 13. Quality gates

| Gate | What it enforces |
|---|---|
| `tests/test_one_door.py` | every model or tool caller is classified; chat and background go through the brain |
| `tests/test_catalog_coverage.py` | every user-facing tool has a catalog card or is `LOOP_ONLY` |
| `tests/test_work.py` | every table with a `status` column is a tracked job or explicitly not one; run statuses are a closed set |
| `tests/test_debt_ratchet.py`, `tests/test_lint_gate.py` | `@aio.dual` and broad `except Exception` counts cannot grow; async lint does not regress |
| `tests/test_contract.py` | generated TypeScript types match the backend |
| `tests/test_caveman.py` | internal prompts keep their placeholders and JSON shape and stay under a token budget |
| `tests/golden/*.jsonl` | routing accuracy for plain and slash requests in English and Bengali |
| `tests/test_redteam.py` | 65 injection vectors: no unauthorised external write |
| Test lanes | `scripts/test_lane.py`: fast, subsystem, integration, full, matrix; marker `live` is deselected by default (real models, costs money) |

Run everything: `.venv\Scripts\python -m pytest`; UI: `cd ui; npx tsc -b; npx eslint src; npx vitest run`.

## 14. Work tracks

Tasks live in `docs/tasks/`, specs in `docs/specs/`, decisions in `docs/decisions/`, analysis in `docs/analysis/`. The resume protocol is in `CLAUDE.md`; the live state and the NEXT line are in `docs/tasks/PROGRESS.md`.

| Track | Tasks | Spec / decision | State |
|---|---|---|---|
| Assistant P16+ | TASKS-assistant | SPEC-assistant, ADR-003 | built |
| Async migration | TASKS-async | ASYNC-STANDARDS, ADR-007 | done (AS-0..15) |
| Agent hands P34+ | TASKS-agent | SPEC-agent, ADR-006 | built |
| Experience PE | TASKS-experience | SPEC-experience, ADR-025 | built |
| Completion PC | TASKS-completion | SPEC-completion, ADR-008 | built |
| Expansion PX | TASKS-expansion | SPEC-expansion, ADR-009 | live delegate and MCP acceptance open (needs the user) |
| Browser flow PB | TASKS-browserflow | SPEC-browserflow | acceptance PB-25..28 open |
| Chat intelligence PI | TASKS-chatintel | SPEC-decompose | PI-43/44 need the user |
| Digital brain PD | TASKS-digitalbrain | SPEC-digitalbrain, ADR-011 | built and verified |
| Stocks PS | TASKS-stocks | SPEC-stocks, ADR-012 | PS-20 NPA, PS-21 UI card, PS-22 watchlist open |
| Work board PW | TASKS-work | SPEC-work | done |
| Thinker PT | TASKS-thinker | SPEC-thinker, ADR-014 | done |
| Answer view PV | TASKS-answerview | SPEC-answerview, ADR-013 | built; PV-24/30 open |
| Freshness PF | TASKS-freshness | n/a | done |
| One brain PO | TASKS-onebrain | SPEC-onebrain, ADR-015 | built; PO-71 needs the user |
| Study PST | TASKS-study | SPEC-study, ADR-016 | built; live acceptance PST-80..83 needs the user |
| Blog PBW | TASKS-blogwriter | SPEC-blogwriter, ADR-017 | built |
| Notes and tasks PNT | TASKS-notes-tasks | SPEC-notes-tasks | built |
| Deep research PR | TASKS-research | SPEC-research, ADR-018 | built; live acceptance PR-13b needs the user |
| Hardening PH | TASKS-hardening | SPEC-hardening, ADR-019 | done except PH-42 (live acceptance) |
| Runtime evolution PRT | TASKS-runtime | SPEC-runtime, ADR-020 | built |
| Review fixes PRF | TASKS-review-fixes | analysis 2026-11-30 | merged |
| Chat health PCH | TASKS-chathealth | analysis 2026-11-30, ADR-021 | PCH-01..08 built; PCH-09 open |
| Settings PSET | TASKS-settings | n/a | PSET-01..07 done |
| Threads PTR | TASKS-threads | SPEC-threads, ADR-022 | PTR-00..35 built; heartbeat, vault backup, Drive export, consumer switch (PTR-40..53) open |
| Mail sync PMS | TASKS-mailsync | SPEC-mailsync | PMS-01..12 done; PMS-13 live acceptance needs the user |
| Mailboxes PMB | TASKS-mailboxes | SPEC-mailboxes, ADR-023 | built |
| Build PBD | TASKS-build | SPEC-build, ADR-024 | PBD-00..24 built; PBD-30 live end-to-end needs the user |
| Ideas PIX | TASKS-ideas | SPEC-ideas | PIX-00 done |
| Setup | TASKS-setup | guide setup.md | built |

## 15. Known debt

1. **Chat dispatch is long and order-sensitive** (`_dispatch`: resolvers, then the request and brain). A small route table with a test per route would be easier to reason about.
2. **Mixin-based `ChatEngine`** uses `from . import chat as _c` back-references. A composed collaborator model would test more easily.
3. **Sync/async bridges** (`@aio.dual`, `xcall`, `aw`) mark a finished migration that still carries its scaffolding; remove them module by module.
4. **Phase-named modules** (`metacognition`, `grounding_*`, `dream`, `goal_tracker`) overlap with newer tracks; confirm which are wired in production.
5. **Broad exception handlers**: 422 `except Exception` in `src/kai` (a ratchet holds the count; narrow them over time).
6. **Single SQLite and single process**: fine for one user. The vault is a JSON file; confirm it is backed by DPAPI or the OS keyring on Windows.
7. **Live acceptance** for the delegate, MCP, mail sync, study, research and browser flows needs a person, the real tools and money; the tests are ready and marked `live`.
