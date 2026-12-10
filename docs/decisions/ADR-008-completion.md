# ADR-008 — Completion Architecture: One Brain, Three Tiers, Durable Runs

Status: accepted · 2026-09-28 · supersedes the cognition-wiring parts of ADR-003 (assistant) and
extends ADR-002 (Claude thinks / local routes), ADR-006 (agent hands), ADR-025 (unified experience).

Track: specs `docs/specs/SPEC-completion.md` (C-*), tasks `docs/tasks/TASKS-completion.md` (PC-*).

## Context

A full read of the codebase (2026-09-28) found the capability and safety spine complete and
production-grade — `tools_registry.py`, `policy.py`, `executor.py`, `browser/runs.py` — but the
cognition layer fragmented into three parallel paths that do not share a tool surface, and two
"hands" subsystems shipped as stubs that report success without acting.

### The three disconnected reasoning paths

| Path | Entry | Tools it can reach |
|---|---|---|
| Regex intent ladder | `_chat_routing._dispatch` | none (hand-written Gmail query strings) |
| ADK CognitiveAgent | `/think`, `/brain`, plan weight `adk` | 6 hand-written fns in `adk_tools.py` |
| AgentLoop | `/browse`, `_chat_agent` | ToolRegistry, but capped at `Risk.READ` in chat |

The ToolRegistry holds ~60 real tools. The component named "the brain" can reach six of them, and
none of them are the user's mail, calendar, browser or desktop. Meanwhile `MemoryCortex`,
`MetacognitiveCritic` and `DreamEngine` are constructed in `services.py` and never read by any
answer path.

### Stubs that lie

`desktop/uia.py` returns `{"ok": True}` from `click`/`type_text`/`send_key` without calling
`SendInput`, and `perceive_window` returns a hardcoded four-element Notepad tree for any window.
`desktop/imagegen.py` draws a solid-fill PNG and never reads its own `local_endpoint`. Both are
marked done in `PROGRESS.md`. A tool that cannot do the thing is worse than a missing tool: the
agent reports success and the user trusts it.

## Decisions

### D1 — Three model tiers, escalate on evidence

| Tier | Engine | Owns |
|---|---|---|
| **L** | Ollama (local) | intent classification, entity/query extraction, short summarisation, embeddings, style and memory writes, *first attempt* at tool-call JSON |
| **H1** | Claude CLI (headless) | planning, review, reflection, code generation, long-horizon tool reasoning, escalation target for L |
| **H2** | Gemini CLI / Google API | image **generation**, image and screen **understanding** (vision), grounded search, H1 failover |

Routing rule: **start at L, escalate on evidence** — two unusable JSON replies, self-assessed
confidence below `MIN_LOCAL_CONF`, a tool loop that ends non-`done`, or an explicit "think harder".
Never start at H unless the *kind* is inherently heavy (`plan`/`review`/`reflect`/`code`) or the
*modality* does not exist locally (image generation, vision).

**Claude cannot generate images.** The instinct to "hand off to Claude for anything the local
text model cannot do" is right for reasoning and wrong for pixels. Modality, not difficulty,
picks the tier: Claude owns code and reasoning, Gemini owns pixels and grounding. `GatewayLLM`
grows a third tier so this is a routing decision in one place, not a per-feature `if`.

### D2 — One brain over one tool surface

Collapse the three paths into a single `Cognition` engine: an `AgentLoop` over the **whole**
`ToolRegistry`, with the tier ladder of D1 built in, `MemoryCortex` recall injected as context,
and `MetacognitiveCritic` as a gate before `Final`. ADK becomes a *pluggable runner* for that same
toolset (registry tools bridged to ADK `FunctionTool`s, every call still going through `Executor`),
not a separate agent with its own six functions. `adk_tools.build_adk_toolset` is deleted.

### D3 — Policy is the only gate; the model sees every tool

`_chat_agent` currently passes `max_risk=Risk.READ`, so the model cannot even *propose* sending
mail. That hides capability at the wrong layer. The review system exists precisely so a model may
propose an external write and a human approves it. Cognition exposes the full registry; `policy.decide`
decides. `max_risk` stays available for genuinely constrained contexts (untrusted-content
summarisation), not as the default for conversation.

### D4 — Durable runs are a platform primitive

`browser/runs.py` is the best code in the repository: persisted history and taint, resume after
approval, resume after human handoff, auto-retry on loop guards, dangling-session cleanup. It is
also welded to the browser. Extract it to a generic `runs.py` keyed by `kind ∈ {chat, browser,
task, routine, desktop}`. Routines gain resume-after-approval (today they stop permanently at the
first review and never continue — `automation/routines.py:262`), and chat gains the ability to act.

### D5 — A stub is never registered

Registration goes through a capability probe. `register_desktop_tools` refuses to register unless
a real UIA backend imports and a real input backend is available; `imagegen` refuses without a
reachable ComfyUI endpoint or a configured Gemini image model. A missing tool makes the agent say
"I can't do that yet". A lying tool makes it say "done".

### D6 — Progress claims are verified mechanically

`tools/verify_progress.py` parses every `PROGRESS.md` / `TASKS-*.md` line for named artifacts
(paths, symbols, test ids) and asserts they exist. Runs in the same gate as ruff. The audit found
`goal_links` querying a `task.prompt` column that has never existed (`store.py:15` defines
`message`), swallowed by a bare `except` — a class of error that survives precisely because nothing
checks claims against the tree.

## Consequences

- One prompt family and one trace format for all agentic work; the run theatre in the UI works for
  browser, code and desktop runs without per-feature plumbing.
- Chat becomes the primary action surface, as intended: "email Ravi that I'll be late" produces a
  review card in the stream instead of a description of what could be done.
- `adk_tools.py` and `_chat_routing`'s `_is_email_query` / `_extract_email_search` /
  `_is_routine_request` regex gates are deleted. This is a behaviour change: phrasing that the
  regexes handled well now depends on the L-tier classifier, so PC-15 carries a golden-set
  regression test built from the existing regex cases.
- Desktop control and image generation go dark until really implemented (PC-03), then come back
  real. Anything that claimed those capabilities must degrade honestly in the meantime.
- Gemini becomes a required-for-full-function dependency (images, vision), not an optional coder
  backend. Text-only installs stay fully functional minus those two modalities.
