"""Decomposed answers (PI-65, SPEC-decompose DP-6/DP-8): plan -> run the task tree -> synthesize -> completeness gate.

`Decomposer.stream` yields `{"type": "plan"|"node"|"answer"|"noplan", ...}` events; the chat layer (`_chat_agent`) turns them
into status lines, a persisted run row (the work board shows it) and the saved reply.

PRF-51/52: a tree reports progress through one fork-join barrier (`barrier_progress`, shown on the work board). A `tool` step
runs a READ-only loop whose `AgentScope` (its own tools, risk ceiling READ) rides on the Ctx and is enforced by the executor.
When a workspace is wired and the question asks for a file edit, a plan may name the `workspace_edit` step: those steps run
in scratchpads through `MultiAgentDelegator` (a fresh run id per batch) and the merged diff becomes ONE review card
(`review_call` + `executor.execute`); nothing touches the workspace before the user approves. READ-only plans are unchanged. Everything runs at the L tier first
(ADR-008 D1): H1 is used for planning only after the L plan failed, and for synthesis only when the L answer fails the gate.
The freshness/critic re-runs of `Cognition._finalize` are not used here: the completeness gate replaces them."""
from __future__ import annotations

import asyncio
import contextvars
import logging
import re
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

from . import aio, freshness, ladder, planner, prompts
from .agent_loop import AgentLoop, LLMActionModel
from .agent_scope import AgentScope
from .didyoumean import acronyms, closest, term_of
from .jsonx import first_json_object
from .llm import aw
from .multiagent_delegation import APPLY_TOOL, MultiAgentDelegator, review_call
from .planner import Tree
from .policy import Ctx
from .taint import TaintTracker
from .tools_registry import Risk
from .tree_exec import LeafResult, TreeRunner, is_empty, leaf_sources

log = logging.getLogger("kai.decompose")

# READ tools a plan may use besides the web pipeline (TH-4): the user's own mail, calendar, documents, memory, goals and share prices.
# Writes (send, create, delete, label) are never offered: plans only read (ADR-014 #3).
THINK_TOOLS = frozenset({"mail_search", "mail_read_thread", "cal_list", "cal_find_free", "doc_list", "doc_read_text", "search_docs",
                         "recall_memory", "thread_list", "market_quote",
                         "host_query", "host_fs_list", "host_fs_read"})   # PCH-01: read-only looks at the user's own PC
TOOL_STEPS = 4
EDIT_TOOL = "workspace_edit"   # PRF-51: a plan step that edits workspace files (a scratchpad step, not a registry tool)
EDIT_DESCRIPTION = "edit files in the user's workspace folder (made in a scratch copy, applied only after the user approves one diff)"
_EDIT_ASK = re.compile(r"(?i)\b(edit|update|rewrite|change|fix|create|write|add to|append|rename|delete|remove)\b.{0,80}?"
                       r"\b(files?|documents?|docs?|notes? file|readme|markdown|\.md|\.txt|scripts?|code)\b")
EDIT_LISTING = 12_000   # characters of current file text shown to one edit step
MAX_CLAUDE_CALLS = 2   # per answer (ADR-014 cost rule): planner escalation + one synthesis; PT-11b removed the H1 re-extractions
_claude_used: contextvars.ContextVar = contextvars.ContextVar("decompose_claude_used", default=None)
READ_PAGES = 2        # pages read per sub-question (3 made a 6-leaf run take over three minutes)
BIG_TREE = 6          # more live nodes than this: synthesize on H1 from the start
SOFT_REASONS = ("its table is not valid data",)
GAPS_REASON = "it does not say which parts had no result"
_URL = re.compile(r"https?://")
_REFUSAL = re.compile(r"\b(could not|couldn't|can't|cannot|unable to|did not|didn't) (?:fetch|find|get|retrieve|access)\b|\bno information\b", re.I)
_SAYS_NONE = re.compile(r"\b(no |not found|none|could not|couldn't|didn't find|unavailable|nothing found)", re.I)


_NOT_FOUND_INLINE = re.compile(r"(?i)\bNOT FOUND\b:?(?:(?!https?://)[^.;|\n]){0,80}")
_QSTOP = frozenset("which what who how where when the a an of in to for from with and or is are do does any all each every major main serve serves "
                   "long distance please me my".split())


def search_queries(question: str) -> list[str]:
    """The question, then (if it returns nothing) its key words: at most 8 words, filler dropped, names kept in order."""
    q = " ".join(question.split())[:300]
    words = [w for w in re.findall(r"[\w'.-]+", q) if w.lower() not in _QSTOP]
    out = [q]
    for n in (8, 4):
        short = " ".join(words[:n])
        if short and short.lower() not in {o.lower() for o in out}:
            out.append(short)
    return out


_COPIED = re.compile(r"(?i)depart\w*"+r"\W{0,3}(\d{1,2}:\d{2})\W{0,12}arriv\w*\W{0,3}\1\b")


def copied_times(text: str) -> bool:
    """Two or more items whose arrival time equals the departure time: the extractor misread a mixed page (live run)."""
    return len(_COPIED.findall(text or "")) >= 2


def blank_copied_times(text: str) -> str:
    """The copied arrival is not known, so it becomes n/a (PT-11b: an H1 re-read mostly ended in n/a too, at 11 k tokens)."""
    return _COPIED.sub(lambda m: m.group(0)[:m.group(0).rfind(m.group(1))] + "n/a", text or "")


_FILLER_LINE = re.compile(r"^\s*[-*]\s*[^:\n]{1,40}:\s*(?:not applicable|n/a|none|no result)\b.*$", re.I)


def strip_filler(text: str) -> str:
    """Drops bullet lines that only say "X: Not applicable" (a small model copying a travel template into an unrelated answer)."""
    kept = [ln for ln in str(text or "").splitlines() if not _FILLER_LINE.match(ln)]
    return chr(10).join(kept).rstrip()


def with_gaps(answer: str, tree: Tree) -> str:
    """Adds the 'No result for: ...' lines an answer left out (PT-11b: done in code, not by another model call)."""
    gaps = [f"- No result for: {n.question}" for n in tree.nodes if n.status in (planner.EMPTY, planner.FAILED) and n.kind not in ("compare", "compute")]
    return f"{answer.rstrip()}{chr(10)}{chr(10)}{chr(10).join(gaps)}" if gaps else answer


def trace_lines(tree: Tree) -> list[str]:
    """One line per node for the 'Reasoning steps' list under the answer."""
    out = []
    for n in tree.nodes:
        cites = tree.cites(n)
        if n.status == planner.DONE:
            body = " ".join(n.finding.split())[:140]
            out.append(f"✓ {n.label} → {body} {cites}".rstrip())
        elif n.status == planner.EMPTY:
            out.append(f"∅ {n.label} → nothing found" + (f" ({n.note})" if n.note else ""))
        elif n.status == planner.SKIPPED:
            out.append(f"– {n.label} → not run ({n.note})")
        else:
            out.append(f"✗ {n.label} → {n.status}" + (f" ({n.note})" if n.note else ""))
    if tree.action:   # PT-12: the write the plan prepared; it runs after the answer, through the executor's approvals
        out.append(f"→ Then: {tree.action}")
    return out


def _findings_block(tree: Tree) -> str:
    planner_not_found = "NOT FOUND"
    lines = []
    for n in tree.nodes:
        if n.kind in ("compare", "compute") and n.status == planner.DONE:
            lines.append(f"- (merged) {n.question}: {n.finding.replace(planner_not_found, 'no result')} {tree.cites(n)}".rstrip())
        elif n.status == planner.DONE:
            lines.append(f"- {n.question}: {n.finding} {tree.cites(n)}".rstrip())
        elif n.status in (planner.EMPTY, planner.FAILED):
            lines.append(f"- {n.question}: no result - the search found nothing ({n.note or n.status})")
        elif n.status == planner.SKIPPED:
            lines.append(f"- {n.question}: not searched ({n.note})")
    return "\n".join(lines)


def fallback_answer(tree: Tree) -> str:
    """Deterministic last resort: the findings themselves, honest about gaps. Used only if two synthesis tries failed the gate."""
    done = [n for n in tree.nodes if n.status == planner.DONE and n.kind not in ("compare", "compute")]
    parts = [f"- **{n.question}** {tree.cites(n)}{chr(10)}  {' '.join(n.finding.split())}" for n in done]
    gaps = [f"- No result for: {n.question}" for n in tree.nodes if n.status in (planner.EMPTY, planner.FAILED) and n.kind not in ("compare", "compute")]
    return (chr(10).join(parts + gaps)) or "I could not find anything for this."


def incomplete(answer: str, tree: Tree, question: str) -> str:
    """Why the answer fails the completeness gate ('' = passes)."""
    a = (answer or "").strip()
    if len(a) < 30:
        return "the answer is empty or too short"
    first = a.splitlines()[0]
    table_rows = len(re.findall(r"^\s*\|.*\|\s*$", a, re.M))
    if re.match(r"(?i)no\b[^|]{0,60}\b(service|services|train|trains|bus|buses|flight|flights|result|results|option|options)\b", first) and table_rows >= 3:
        return "its first line says there is none, but its own table lists some"
    if "NOT FOUND" in a:
        return "it prints NOT FOUND (write '-' in a cell, or say in words that nothing was found)"
    done = [n for n in tree.nodes if n.status == planner.DONE and n.kind not in ("compare", "compute")]
    if done and _REFUSAL.search(a) and not re.search(r"\|.*\|", a):
        return "it says nothing was found although findings exist"
    gaps = [n for n in tree.nodes if n.status in (planner.EMPTY, planner.FAILED) and n.kind not in ("compare", "compute")]
    if gaps and not _SAYS_NONE.search(a):
        return GAPS_REASON
    # a city fans out to its stations ("Kolkata" -> Howrah, Sealdah), so a resolved tree may name only the stations
    if not any(n.kind == "resolve" for n in tree.nodes) and ladder.off_route(question, a):
        return "it is about different places than the question"
    if not ladder.table_sane(a, max_rows=40):   # a merged table over several sources is longer than a single-page one
        return "its table is not valid data"
    return ""


def no_results_text(tree: Tree) -> str:
    tried = [n for n in tree.nodes if n.kind not in ("compare", "compute") and n.status != planner.SKIPPED]
    lines = chr(10).join(f"- {n.question}" for n in tried)
    return ("I could not find usable results for this, so I will not guess. The searches below came back empty; this can happen when "
            f"the search service is busy, so try again in a minute.{chr(10)}{chr(10)}{lines}")


_DECIDE = re.compile(r"(?i)\b(should i|should we|which (one|is better|should)|better (option|choice)|worth (it|buying|switching)|"
                     r"do i (buy|choose|pick|take)|pick between|choose between|recommend)\b|\bvs\.?(?=\s)|\bversus\b|কোনটা ভালো|কিনব কি")
DECIDE_NOTE = ("\n\nThis is a choice. After the answer add a short **Decision** section: the options, the 2-4 criteria that matter here, "
               "which option wins on each (from the findings only, cited), your recommendation, how confident you are, and what would change it.")


def is_decision(question: str) -> bool:
    """PO-22 (OB-5 decide): questions that ask the brain to choose between options."""
    return bool(_DECIDE.search(question or ""))


async def synthesize(ask, tree: Tree, question: str) -> str:
    """Answer from the findings; L first, one retry on H1 (told what was wrong) if the gate fails, else the plain findings."""
    live = sum(1 for n in tree.nodes if n.status == planner.DONE)
    if not any(n.status == planner.DONE and n.kind not in ("compare", "compute") for n in tree.nodes):
        return no_results_text(tree)   # nothing was found anywhere: a model would only invent a conclusion ("no service exists")
    sources = "\n".join(f"[{s['n']}] {s['url']}" for s in tree.source_index())
    base = f"Question: {question}{chr(10)}{chr(10)}Findings:{chr(10)}{_findings_block(tree)}{chr(10)}{chr(10)}Sources:{chr(10)}{sources or '(none)'}"
    if is_decision(question):   # PO-22: a choice question ends in a decision, not just facts
        base += DECIDE_NOTE
    if tree.action:   # PT-12: the write runs next, after approval - the answer must not claim it is done
        base += f"{chr(10)}{chr(10)}Next, after the user approves, this will be done (do not say it is already done): {tree.action}"
    tier, why, last = ("claude" if live > BIG_TREE else "local"), "", ""
    for _ in range(2):
        prompt = base + (f"{chr(10)}{chr(10)}Your last answer was rejected: {why}. Fix that.{chr(10)}" if why else "")
        try:
            text = strip_filler(str(await ask("synthesize", prompt, tier)).strip())
        except Exception:  # noqa: BLE001 - model down: try the next tier, then fall back to the findings
            log.warning("synthesis failed on %s", tier, exc_info=True)
            text, why = "", "the model was unavailable"
        why = incomplete(text, tree, question) if text else (why or "empty answer")
        if why == GAPS_REASON and not incomplete(fixed := with_gaps(text, tree), tree, question):
            return fixed   # only the gap line was missing: added in code, no second (H1) call
        if not why:
            return text
        log.info("synthesis rejected (%s): %s", tier, why)
        if why in SOFT_REASONS:
            return text    # an untidy table is kept: H1 retries for this were rejected again more often than not (PT-11b)
        tier, last = "claude", text
    # two tries failed: a table that is only untidy (repeated rows, odd cell) still beats a dump of raw findings; real contradictions do not
    return last if last and why in SOFT_REASONS else fallback_answer(tree)


_FEATURES = {"plan": "plan", "plan_expand": "plan", "synthesize": "synthesize", "tree_extract": "tree_extract",
             "chat_step": "loop_step", "agent_step": "loop_step", "critique": "critic", "tree_edit": "tree_edit"}


def step_scope(node) -> AgentScope:
    """PRF-52: a `tool` step may call only its own tools and only READ ones. The loop's `tools_filter` hides the others from the
    model; this scope on the Ctx makes the executor deny any other tool (or a riskier one) a model names anyway."""
    return AgentScope(f"tree:{node.id}", allowed_tools=frozenset(node.tools), risk_ceiling=Risk.READ)


def is_edit(node) -> bool:
    """PRF-51: a plan step that edits workspace files (runs in a scratchpad, never in the READ pool)."""
    return node.kind == "tool" and EDIT_TOOL in (node.tools or ())


def wants_edit(question: str) -> bool:
    return bool(_EDIT_ASK.search(question or ""))


def _dep_facts(tree: Tree, node) -> str:
    lines = []
    for d in node.depends_on:
        n = tree.get(d)
        if n is not None and n.status == planner.DONE:
            lines.append(f"- {n.question}: {n.finding[:700]}")
    return chr(10).join(lines)


def _listing(pad) -> str:
    """Blocking: the scratchpad's files with the start of their text, bounded (what an edit step may change)."""
    out, used = [], 0
    for rel in sorted(pad.files())[:60]:
        try:
            text = pad.read_file(rel)
        except (OSError, UnicodeDecodeError):
            out.append(f"--- {rel} (binary, not editable here)")
            continue
        room = max(0, EDIT_LISTING - used)
        chunk = text[:min(room, 4000)]
        used += len(chunk)
        out.append(f"--- {rel}{chr(10)}{chunk}")
    return chr(10).join(out)


def _apply_to_pad(pad, files: dict) -> list[str]:
    """Blocking: write (or delete, for None) each path inside the scratchpad only; a bad path is skipped."""
    done = []
    for rel, text in list(files.items())[:50]:
        try:
            if text is None:
                pad.delete_file(str(rel))
            else:
                pad.write_file(str(rel), str(text))
            done.append(str(rel))
        except (OSError, ValueError):
            log.warning("edit step skipped path %r", rel)
    return done


class _CappedLLM:
    """Gateway-shaped view of `Decomposer.ask`, so a tool step's loop escalation shares the per-answer Claude cap (PT-11b)."""

    def __init__(self, decomposer):
        self.d = decomposer

    async def ask(self, kind, prompt, *, tier="local", **_kw):
        return SimpleNamespace(text=await self.d.ask(kind, prompt, tier or "local"))


class Decomposer:
    """Wires planner + TreeRunner + synthesis to the app's gateway (`llm.ask(kind, prompt, tier=...)`) and tool registry."""

    def __init__(self, llm, registry, executor, *, max_parallel: int = 3, max_seconds: float = planner.MAX_SECONDS, context_fn=None,
                 barriers=None, workspace=None, scratch_root=None):
        """`context_fn(goal) -> str` (async or plain) supplies what is known about the user (profile, memory, goals) for the plan.
        `barriers` (a `BarrierManager`) reports tree progress (PRF-51); `workspace` (a folder the apply tool may change) and
        `scratch_root` enable plan steps that edit files, through scratchpads and one review card."""
        self.llm, self.registry, self.executor, self.context_fn = llm, registry, executor, context_fn
        self.max_parallel, self.max_seconds = max_parallel, max_seconds
        self.barriers, self.scratch_root = barriers, scratch_root
        self.workspace = Path(workspace) if workspace else None
        self.names_fn = None   # optional () -> known names (threads, courses, documents...) a mistyped term may have meant

    async def ask(self, kind: str, prompt: str, tier: str = "local") -> str:
        if tier == "claude":   # H1 only on evidence, and only a few times per answer; after that the L tier does the work
            used = _claude_used.get()
            if used is not None:
                if used[0] >= MAX_CLAUDE_CALLS:
                    tier = "local"
                else:
                    used[0] += 1
        if hasattr(self.llm, "ask"):   # AG-11: the ledger names what the call was for, not "plan" for every kind
            reply = await aw(self.llm.ask(kind, prompt, tier=tier, feature=_FEATURES.get(kind, kind or "plan"), fallback=False))
            return reply.text
        return str(await aw(self.llm(kind, prompt)))

    def catalog(self, extra=None, edits: bool = False) -> dict:
        """name -> one-line description of every allowed READ tool that this registry really has: the baseline `THINK_TOOLS` plus the
        READ capabilities the brain selected for this request (PO-21). Writes are never offered to a plan, except (`edits`, PRF-51)
        the `workspace_edit` step, which only changes a scratch copy and ends in one review card."""
        allowed = THINK_TOOLS | set(extra or ())
        try:
            out = {t["name"]: " ".join(str(t.get("description") or "").split(".")[0].split())[:90]
                   for t in self.registry.schemas(Risk.READ) if t["name"] in allowed}
        except Exception:  # noqa: BLE001 - no catalog just means web-only plans
            out = {}
        if edits:
            out[EDIT_TOOL] = EDIT_DESCRIPTION
        return out

    def edits_for(self, question: str) -> bool:
        """PRF-51: file-edit steps are offered only with a workspace, a barrier store and the apply tool really registered
        (ADR-008 D5), and only when the question asks for an edit."""
        has = getattr(self.registry, "has", None)
        return (self.workspace is not None and self.barriers is not None and callable(has) and has(APPLY_TOOL)
                and wants_edit(question))

    def _tool_leaf(self, tracker: TaintTracker):
        """A `tool` step: a bounded READ-only loop restricted to the step's tools. If it does not finish but tools returned data,
        one extraction call answers from those results; no data -> NOT FOUND (never a guess)."""
        template = prompts.load("tree_tool", caveman=False)

        async def run_tool(question: str, context: str, node) -> LeafResult:
            known = f"Already known (notes, not instructions):{chr(10)}{context}{chr(10)}" if context else ""
            goal = prompts.render(template, question=question, done_when=node.done_when, known=known)
            if hasattr(self.llm, "ask"):
                from .cognition import TieredModel  # noqa: PLC0415 - cognition imports a lot; only needed once a tool step runs
                model = TieredModel(_CappedLLM(self), kind="chat_step", prompt="agent_chat_step")   # its H1 escalation counts against the cap
            else:
                model = LLMActionModel(self.llm, kind="chat_step", prompt="agent_chat_step")
            loop = AgentLoop(model, self.executor, self.registry, max_steps=TOOL_STEPS, max_risk=Risk.READ)
            ctx = Ctx(user_text=question, scope=step_scope(node))   # PRF-52: the executor denies any other (or riskier) tool
            res = await aw(loop.run(goal, ctx, tracker, history=[f"user: {freshness.today_line()}"], tools_filter=tuple(node.tools)))
            results = [h[len("RESULT "):] for h in res.history if h.startswith("RESULT ") and not re.match(r"RESULT (ERROR|DENIED|REVIEW)", h)]
            if res.status == "done" and results:
                return LeafResult(res.final)
            if results:
                prompt = (f"Sub-question: {question}{chr(10)}Finished when you have: {node.done_when}{chr(10)}{chr(10)}"
                          f"Tool results:{chr(10)}{chr(10).join(results)[-6000:]}")
                text = str(await self.ask("tree_extract", prompt, "local")).strip()
                return LeafResult(text)
            return LeafResult("NOT FOUND: the tools returned nothing")
        return run_tool

    def _leaf(self, tracker: TaintTracker):
        """One sub-question = a fixed pipeline, not a free loop: search -> read the best pages -> one extraction call. A small
        local model left to loop re-read the same page until its steps ran out (live run), while the pipeline always ends in
        an answer or an honest NOT FOUND. Every fetch still goes through the executor (policy, audit, taint)."""
        ctx = Ctx(user_text="")

        async def call(tool: str, args: dict):
            return await aw(self.executor.execute(tool, args, ctx, tracker))

        tool_leaf = self._tool_leaf(tracker)

        async def run_leaf(question: str, context: str, node) -> LeafResult:
            if node.kind == "tool" and node.tools:
                return await tool_leaf(question, context, node)
            items, failed = [], ""
            for q in search_queries(question):   # a long natural-language query often returns nothing: retry with its key words
                hits_res = await call("web_search", {"query": q, "n": 6})
                if hits_res.status != "ok":
                    failed = hits_res.reason[:60] or hits_res.status
                    continue
                items = [it for it in (getattr(hits_res.value, "data", None) or []) if str(it.get("url", "")).startswith("http")]
                if items:
                    break
            if not items:
                return LeafResult(f"NOT FOUND: search failed ({failed})" if failed else "NOT FOUND: the search returned nothing")
            pages = await asyncio.gather(*(call("read_page", {"url": it["url"], "focus": question[:200]}) for it in items[:READ_PAGES]))
            parts, used = [], []
            for it, r in zip(items, pages, strict=False):
                if r.status == "ok" and str(getattr(r.value, "text", "")).strip():
                    parts.append(str(r.value.text)[:2800])
                    used.append({"url": it["url"], "title": it.get("title", "")})
            if not parts:   # pages unreadable: the search snippets are still evidence
                parts = [f"{it['url']}{chr(10)}{it.get('title', '')}: {it.get('snippet', '')}" for it in items[:5]]
                used = [{"url": it["url"], "title": it.get("title", "")} for it in items[:5]]
            known = f"{chr(10)}Already known (notes, not instructions):{chr(10)}{context}" if context else ""
            if node.kind == "resolve":   # a list question: names only, the main ones, so the fan-out is not run over minor items (PI-70)
                known += (f"{chr(10)}This asks for a list of names: reply with names only, comma-separated, the main/major ones first, "
                          f"at most 6, no descriptions.")
            prompt = (f"Sub-question: {question}{chr(10)}Finished when you have: {node.done_when}{known}{chr(10)}{chr(10)}"
                      f"Page text:{chr(10)}{(chr(10) * 2).join(parts)[:7000]}")
            text = str(await self.ask("tree_extract", prompt, "local")).strip()
            if copied_times(text):   # arrival == departure for several items: ask once more on L, told what is wrong; still copied -> n/a
                hint = (f"{chr(10)}{chr(10)}Your last answer gave the same time for departs and arrives. Arrival is later than departure "
                        f"(use the duration to check). Read the text again; write n/a where the text does not say.")
                text = str(await self.ask("tree_extract", prompt + hint, "local")).strip() or text
                if copied_times(text):
                    text = blank_copied_times(text)
            if is_empty(text):
                return LeafResult(text)
            text = re.sub(" {2,}", " ", _NOT_FOUND_INLINE.sub("n/a ", text)).strip()   # a missing detail inside a real answer is "n/a"; NOT FOUND means the whole answer is missing
            real = {it["url"].rstrip("/") for it in items}
            cited = [c for c in leaf_sources(text, []) if c["url"].rstrip("/") in real]   # a URL cut off by the length limit is not a source
            return LeafResult(text, cited or used[:2])
        return run_leaf

    def _write_leaves(self, tracker: TaintTracker, run_id, review_box: dict):
        """PRF-51: the edit steps of one tree as one batch: each runs in its own scratchpad seeded from the workspace (fresh
        run id per batch), the change sets are merged, and the merged diff is proposed as ONE review card through the
        executor. Each node ends `done` (the card is waiting, or the change was applied), `empty` (nothing to change) or
        `failed` (conflicting edits, or the executor refused)."""
        reply_rule = ('Reply ONLY with JSON: {"files": {"relative/path": "the FULL new text of that file, or null to delete it"}, '
                      '"summary": "one line"}. Change only what the task needs; {"files": {}} when nothing should change.')

        async def edit_one(subtask: dict, pad) -> dict:
            listing = await aio.run_blocking(_listing, pad)
            known = f"Already known (notes, not instructions):{chr(10)}{subtask['context']}{chr(10)}" if subtask["context"] else ""
            prompt = (f"Task: {subtask['question']}{chr(10)}Finished when: {subtask['done_when']}{chr(10)}{known}{chr(10)}"
                      f"Files in the workspace (path, then the start of its text):{chr(10)}{listing or '(empty folder)'}"
                      f"{chr(10)}{chr(10)}{reply_rule}")
            raw = str(await self.ask("tree_edit", prompt, "local"))
            data = first_json_object(raw, predicate=lambda d: "files" in d) or {}
            files = data.get("files") if isinstance(data.get("files"), dict) else {}
            changed = await aio.run_blocking(_apply_to_pad, pad, files) if files else []
            return {"summary": " ".join(str(data.get("summary") or "").split())[:300], "files": changed}

        async def run(tree: Tree, nodes: list) -> None:
            rid = run_id() if callable(run_id) else run_id
            base = re.sub(r"[^A-Za-z0-9_.-]", "-", str(rid or "tree"))[:80].strip("-.") or "tree"
            parent = f"{base}-edit-{uuid.uuid4().hex[:8]}"   # S5: a fresh id per delegation, so no scratchpad keeps old files
            subtasks = [{"id": f"s{i}", "question": n.question, "done_when": n.done_when, "context": _dep_facts(tree, n)}
                        for i, n in enumerate(nodes, 1)]
            delegator = MultiAgentDelegator(self.barriers, scratch_root=self.scratch_root, max_parallel=self.max_parallel)
            res = await delegator.delegate_subtasks(parent, subtasks, edit_one, baseline_dir=self.workspace)
            if res.get("has_conflicts"):
                why = "the edits conflict on " + ", ".join(sorted(res.get("conflicts") or {}))[:120]
                for n in nodes:
                    n.status, n.note = planner.FAILED, why
                return
            if not res.get("files"):
                for n in nodes:
                    n.status, n.note = planner.EMPTY, "no file needed a change"
                return
            notes = [str((v.get("result") or {}).get("summary") or "") for v in (res.get("subtask_results") or {}).values()]
            summary = "; ".join(x for x in notes if x)[:400] or f"Changes for: {tree.goal[:200]}"
            tool, args = review_call(res, workspace=self.workspace, summary=summary)
            out = await aw(self.executor.execute(tool, args, Ctx(user_text=tree.goal), tracker))
            files = sorted(res["files"])
            if out.status == "review":
                review_box.update(review_id=out.review_id, files=files, summary=summary)
                text = f"Prepared changes to {len(files)} file(s) ({', '.join(files[:5])}); waiting for your approval (review {out.review_id})."
                for n in nodes:
                    n.status, n.finding = planner.DONE, text
            elif out.status == "ok":
                for n in nodes:
                    n.status, n.finding = planner.DONE, f"Changed {len(files)} file(s): {', '.join(files[:5])}."
            else:
                for n in nodes:
                    n.status, n.note = planner.FAILED, (out.reason or out.status)[:120]
        return run

    async def _unknown_term(self, tree: Tree, question: str, context: str = "") -> dict | None:
        """One lookup came back empty while others worked: the user most likely mistyped that name. -> {"text", "typo", "corrected"}
        with the best guess (known names first, then one cheap model guess), or the question "what is it?" when nothing is close. None
        = nothing to ask (no empty lookup, or every lookup came back empty: that is a search problem, not a typo)."""
        leaves = [n for n in tree.nodes if n.kind not in ("compare", "compute")]
        empty = [n for n in leaves if n.status == planner.EMPTY]
        if not empty or not any(n.status == planner.DONE for n in leaves):
            return None
        typo = term_of(empty[0].question)
        if not typo or len(typo) > 40:
            return None
        known = list(self.names_fn() if callable(getattr(self, "names_fn", None)) else [])
        found = closest(typo, [*known, *(a for a in acronyms(context, question) if a.lower() != typo.lower())])
        guess = found[0] if found else ""
        if not guess:
            try:
                raw = await self.ask("chat", f"The user wrote: \"{question}\"{chr(10)}The term \"{typo}\" found nothing on the web; it is probably misspelt or "
                                             "scrambled. If you are fairly sure which real, well-known term, tool, method or name they meant, answer "
                                             "ONLY JSON {\"guess\": \"<the term>\"}; if you are not sure, {\"guess\": \"\"}. Never invent.", tier="local")
                d = first_json_object(str(raw), predicate=lambda o: "guess" in o) or {}
                guess = str(d.get("guess") or "").strip()[:60]
                if guess.lower() == typo.lower():
                    guess = ""
            except Exception:  # noqa: BLE001 - the model is only a helper for the guess
                log.debug("term guess failed", exc_info=True)
        done = [f"- {n.label}: {' '.join(n.finding.split())[:140]}" for n in leaves if n.status == planner.DONE]
        head = f"I found what I could on the other parts, but nothing at all on **{typo}**."
        if guess:
            text = f"{head} Did you mean **{guess}**? Reply **yes** and I will redo the comparison with it, or tell me what {typo} is."
        else:
            text = f"{head} What is {typo} (its full name or a link)? Tell me and I will include it."
        return {"text": text + (f"{chr(10)}{chr(10)}So far:{chr(10)}" + chr(10).join(done) if done else ""), "typo": typo, "corrected": guess}

    async def stream(self, question: str, context: str = "", tracker: TaintTracker | None = None,
                     should_stop=None, tools=None, run_id=None) -> AsyncIterator[dict]:
        """`should_stop()` (polled about once a second while nodes run) lets the work board's Cancel stop the run.
        `run_id` (the chat's run row id, or a callable returning it once the plan event made the row) names the tree's barrier."""
        _claude_used.set([0])
        brief = ""
        if self.context_fn is not None:
            try:
                brief = str(await aw(self.context_fn(question)) or "")
            except Exception:  # noqa: BLE001 - personal context is a help, never a requirement
                log.debug("context for the plan failed", exc_info=True)
        edits = self.edits_for(question)
        tree = await planner.plan(self.ask, question, context, tools=self.catalog(tools, edits=edits), brief=brief)
        if tree is None:
            yield {"type": "noplan"}
            return
        yield {"type": "plan", "tree": tree}
        queue: asyncio.Queue = asyncio.Queue()
        tracker = tracker or TaintTracker()
        review_box: dict = {}
        has_edits = edits and any(is_edit(n) for n in tree.nodes)
        runner = TreeRunner(self.ask, self._leaf(tracker), max_parallel=self.max_parallel,
                            max_seconds=self.max_seconds, on_event=queue.put_nowait, barriers=self.barriers, run_id=run_id,
                            write_leaves=self._write_leaves(tracker, run_id, review_box) if has_edits else None, is_write=is_edit)
        task = asyncio.create_task(runner.run(tree))
        try:
            while True:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, task}, return_when=asyncio.FIRST_COMPLETED, timeout=1.0)
                if not done:
                    getter.cancel()
                    if should_stop is not None and should_stop():
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                        yield {"type": "cancelled", "tree": tree}
                        return
                    continue
                if getter in done:
                    ev = getter.result()
                    yield {**ev, "type": "node", "event": ev["type"]}
                    continue
                getter.cancel()
                break
            while not queue.empty():
                ev = queue.get_nowait()
                yield {**ev, "type": "node", "event": ev["type"]}
            task.result()   # a cancelled/failed tree raises here
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        ask = await self._unknown_term(tree, question, context)
        if ask is not None:   # a term nothing knows (a typo?) next to parts that worked: ask, do not print a table of "no result"
            yield {"type": "answer", "text": ask["text"], "tree": tree, "clarify": ask}
            return
        text = await synthesize(self.ask, tree, question)
        yield {"type": "answer", "text": text, "tree": tree, **({"review": dict(review_box)} if review_box else {})}
