"""Run a task tree (PI-63/64, SPEC-decompose DP-4/DP-5).

Ready nodes (all dependencies finished) run in parallel, at most `max_parallel` at a time. `lookup`/`resolve` nodes call
`run_leaf` (one bounded AgentLoop with web_search/read_page); `compare`/`compute` nodes are one tool-less model call over
their dependencies' findings. A finished `resolve` node may add child lookups (stations found -> one lookup per station),
bounded by node/depth/time caps; whatever does not fit is recorded as skipped with the reason, never silently dropped.
A node that found nothing is `empty`; nothing is invented. Cancelling the awaiting task cancels every running node.

Fork-join (PRF-51): with `barriers` the runner opens one `orchestrator_barrier` per tree over the planned nodes, reports each
node as it finishes (`barrier_progress` events feed the work board and the chat card) and cancels it on stop. Nodes added by
expansion are covered by their parent (it stays `expanding` until they are added). With `write_leaves`, nodes that edit
files (`is_write`) are not run in the pool: once every other node that can run has run, the ready write nodes go out as ONE
batch (`write_leaves(tree, nodes)`: scratchpads, one merged diff, one review card). READ-only trees never use it."""
from __future__ import annotations

import asyncio
import datetime
import logging
import re
import sqlite3
import time
import uuid

from . import planner as P
from .errors import AppError
from .jsonx import first_json_object
from .planner import Node, Tree

log = logging.getLogger("kai.tree")

NOT_FOUND = "NOT FOUND"
FINDING_CAP = 700
_MINOR = re.compile(r"(?i)\b(metro|halt|tram|suburban|circular|local train)\b")   # PI-70: minor stops are not worth a lookup each
_MAIN = re.compile(r"(?i)\b(junction|jn|terminal|terminus|central|international|main)\b")
_ALIAS_NOISE = re.compile(r"(?i)\([^)]*\)|\b(junction|jn|terminal|terminus|station|railway|rly|airport)\b")


def rank_items(items: list) -> list:
    """PI-70: one child per real place - 'Howrah' and 'Howrah Junction (HWH)' are one station (the first spelling is kept) - and main
    terminals (junction, terminal, central, international) first, so a node cap skips the minor ones, not the big ones."""
    groups: dict[str, list] = {}
    for it in items:
        q = str((it or {}).get("question") or "")
        key = " ".join(_ALIAS_NOISE.sub(" ", q).lower().split())
        groups.setdefault(key, []).append(it)
    merged = [(g[0], any(_MAIN.search(str((x or {}).get("question") or "")) for x in g)) for g in groups.values()]
    return [it for it, _ in sorted(merged, key=lambda p: not p[1])]   # stable: the model's own order breaks ties
_URL = re.compile(r"https?://[^\s<>()\[\]\"']+[^\s<>()\[\]\"'.,;:!?]")


def is_empty(text: str) -> bool:
    t = (text or "").strip()
    return not t or t.upper().startswith(NOT_FOUND)


def leaf_sources(text: str, history: list[str]) -> list[dict]:
    """URLs the finding cites; else the pages read; else the first search hit. Real URLs only, at most 3."""
    seen: list[str] = []

    def add(u):
        u = u.rstrip(".,")
        if u not in seen:
            seen.append(u)
    for u in _URL.findall(text or ""):
        add(u)
    if not seen:
        pages, hits, tool = [], [], None
        for line in history:
            if line.startswith("ACTION "):
                tool = line.split(" ", 2)[1]
            elif line.startswith("RESULT "):
                m = _URL.search(line)
                if m and tool == "read_page":
                    pages.append(m.group(0))
                elif m and tool == "web_search":
                    hits.append(m.group(0))
                tool = None
        for u in pages or hits[:1]:
            add(u)
    return [{"url": u, "title": ""} for u in seen[:3]]


class LeafResult:
    def __init__(self, text: str = "", sources: list[dict] | None = None):
        self.text, self.sources = text, sources or []


def _facts(tree: Tree, ids: list[str], cap: int = FINDING_CAP) -> str:
    lines = []
    for i in ids:
        n = tree.get(i)
        if n is not None:
            body = n.finding[:cap] if n.status == P.DONE else f"{NOT_FOUND} ({n.note or n.status})"
            lines.append(f"- {n.question}: {body} {tree.cites(n)}".rstrip())
    return "\n".join(lines)


class TreeRunner:
    """`ask(kind, prompt, tier) -> str` for expand/merge calls; `run_leaf(question, context, node) -> LeafResult` for searches.
    `barriers` (a `BarrierManager`) and `run_id` (the parent run id, or a callable returning it) report progress; `write_leaves`
    (async `(tree, nodes) -> None`, sets each node's status/finding) runs the nodes `is_write(node)` picks, as one batch."""

    def __init__(self, ask, run_leaf, *, max_parallel: int = 3, max_seconds: float = P.MAX_SECONDS, clock=time.monotonic,
                 on_event=None, expand: bool = True, barriers=None, run_id=None, write_leaves=None, is_write=None):
        self.ask, self.run_leaf, self.max_parallel = ask, run_leaf, max_parallel
        self.max_seconds, self.clock, self.on_event, self.expand = max_seconds, clock, on_event, expand
        self.barriers, self.run_id = barriers, run_id
        self.write_leaves = write_leaves
        self.is_write = is_write or (lambda n: False)
        self.barrier_id: str | None = None
        self._tracked: set[str] = set()
        self._reported: set[str] = set()

    def parent_run_id(self) -> str:
        rid = self.run_id() if callable(self.run_id) else self.run_id
        return str(rid) if rid else f"tree-{uuid.uuid4().hex[:12]}"

    async def _open_barrier(self, tree: Tree) -> None:
        if self.barriers is None:
            return
        ids = [n.id for n in tree.nodes]
        try:
            self.barrier_id = await self.barriers.create(self.parent_run_id(), ids)
            self._tracked = set(ids)
        except (sqlite3.Error, ValueError):   # progress is an extra: the tree still runs without it
            log.warning("could not open the tree barrier", exc_info=True)

    async def _report(self, node: Node) -> None:
        if self.barrier_id is None or node.id not in self._tracked or node.id in self._reported:
            return
        self._reported.add(node.id)
        try:
            await self.barriers.task_completed(self.barrier_id, node.id, success=node.status in (P.DONE, P.EMPTY),
                                               result={"status": node.status, "note": (node.note or "")[:200]})
        except (sqlite3.Error, ValueError):
            log.warning("tree barrier report failed for %s", node.id, exc_info=True)

    async def _cancel_barrier(self, reason: str) -> None:
        if self.barrier_id is None:
            return
        try:
            await self.barriers.cancel(self.barrier_id, reason)
        except (sqlite3.Error, ValueError):
            log.warning("tree barrier cancel failed", exc_info=True)

    async def _emit(self, tree: Tree, node: Node | None, kind: str = "node"):
        if node is not None and node.status in P.FINISHED and not node.at:
            node.at = datetime.datetime.now(datetime.UTC).isoformat()
        if node is not None and node.status in P.FINISHED:
            await self._report(node)
        if self.on_event is not None:
            try:
                r = self.on_event({"type": kind, "id": node.id if node else None, "status": node.status if node else None, "tree": tree})
                if asyncio.iscoroutine(r):
                    await r
            except Exception:  # noqa: BLE001 - an observer must never break the run
                log.debug("tree observer failed", exc_info=True)

    async def run(self, tree: Tree) -> Tree:
        """Rolling pool: a node starts the moment a slot is free and its dependencies have finished (no waiting for the slowest of a batch)."""
        t0 = self.clock()
        running: set[asyncio.Task] = set()
        await self._open_barrier(tree)
        try:
            while True:
                if self.clock() - t0 > self.max_seconds:
                    for n in tree.nodes:
                        if n.status == P.TODO:
                            n.status, n.note = P.SKIPPED, "time limit reached"
                            await self._emit(tree, n)
                else:
                    for n in tree.ready():
                        if len(running) >= self.max_parallel:
                            break
                        if self.write_leaves is not None and self.is_write(n):
                            continue   # PRF-51: write nodes wait for one batch, below
                        n.status = P.RUNNING
                        await self._emit(tree, n)
                        running.add(asyncio.create_task(self._one(tree, n, t0)))
                if not running:
                    writes = [n for n in tree.ready() if self.write_leaves is not None and self.is_write(n)]
                    if writes and self.clock() - t0 <= self.max_seconds:
                        await self._writes(tree, writes)
                        continue   # nodes that waited for the edits may be ready now
                    for n in tree.nodes:   # nothing running, nothing ready: cannot happen with a validated tree; never spin
                        if n.status == P.TODO:
                            n.status, n.note = P.SKIPPED, "blocked"
                            await self._report(n)   # the barrier hears of it; the event stream stays as it was
                    break
                done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                running -= done
                for d in done:
                    d.result()
        except asyncio.CancelledError:
            for t in running:
                t.cancel()
            await asyncio.gather(*running, return_exceptions=True)
            for n in tree.nodes:
                if n.status in (P.RUNNING, P.TODO):
                    n.status, n.note = P.SKIPPED, "cancelled"
                elif n.status == P.EXPANDING:   # its own finding is complete; only the children were cut short
                    n.status = P.DONE
            await asyncio.shield(self._cancel_barrier("stopped"))
            await self._emit(tree, None, "cancelled")
            raise
        await self._emit(tree, None, "finished")
        return tree

    async def _writes(self, tree: Tree, nodes: list[Node]) -> None:
        """PRF-51: the ready write nodes as one batch; `write_leaves` sets each node's status and finding."""
        for n in nodes:
            n.status = P.RUNNING
            await self._emit(tree, n)
        try:
            await self.write_leaves(tree, nodes)
        except asyncio.CancelledError:
            raise
        except (AppError, OSError, ValueError, TypeError, sqlite3.Error) as e:   # a broken edit batch must not sink the read steps
            log.warning("write leaves failed", exc_info=True)
            for n in nodes:
                n.status, n.note = P.FAILED, f"{type(e).__name__}: {str(e)[:100]}"
        for n in nodes:
            if n.status not in P.FINISHED:
                n.status, n.note = P.FAILED, n.note or "the edit did not finish"
            await self._emit(tree, n)

    def _left(self, t0: float) -> float:
        """AG-9: seconds of the tree budget left for one node (at least 1 s: the node was started inside the budget)."""
        return max(1.0, self.max_seconds - (self.clock() - t0))

    async def _one(self, tree: Tree, n: Node, t0: float):
        try:
            if n.kind in ("compare", "compute"):
                n.finding = await asyncio.wait_for(self._merge(tree, n), self._left(t0))
                n.sources = [s for d in n.depends_on if (dn := tree.get(d)) for s in dn.sources][:6]
            else:
                ctx = _facts(tree, [*n.depends_on, *([n.parent] if n.parent else [])])
                r = await asyncio.wait_for(self.run_leaf(n.question, ctx, n), self._left(t0))   # a hung leaf cannot pass the cap
                n.finding, n.sources = (r.text or "").strip()[:FINDING_CAP], r.sources
            n.status = P.EMPTY if is_empty(n.finding) else P.DONE
            if n.status == P.EMPTY:
                n.note = n.finding[len(NOT_FOUND):].lstrip(": ") or "nothing found"
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            n.status, n.note = P.SKIPPED, "time limit reached"
        except Exception as e:  # noqa: BLE001 - one broken node must not sink the run
            log.warning("tree node %s failed", n.id, exc_info=True)
            n.status, n.note = P.FAILED, f"{type(e).__name__}: {str(e)[:100]}"
        if n.status == P.DONE and n.kind == "resolve" and self.expand and self.clock() - t0 <= self.max_seconds:
            # AG-10: not finished while its children are added - a merge that depends on it must not start in between
            n.status = P.EXPANDING
            await self._emit(tree, n)
            try:
                await self._expand(tree, n)
            finally:
                n.status = P.DONE
        await self._emit(tree, n)

    async def _merge(self, tree: Tree, n: Node) -> str:
        deps = _facts(tree, n.depends_on, cap=FINDING_CAP)
        prompt = f"Step: {n.question}{chr(10)}Finished when: {n.done_when}{chr(10)}{chr(10)}Findings:{chr(10)}{deps}"
        return str(await self.ask("tree_merge", prompt, "local")).strip()

    async def _expand(self, tree: Tree, n: Node):
        """A resolved list (stations, airports, variants) becomes one child lookup per item; merge steps wait for the children."""
        runnable = sum(1 for x in tree.nodes if x.status != P.SKIPPED)
        room = max(0, tree.max_nodes - runnable)
        prompt = (f"Goal: {tree.goal}{chr(10)}Finished sub-question: {n.question}{chr(10)}Its answer: {n.finding}{chr(10)}"
                  f"Allowed children: {max(room, 1) if n.depth < tree.max_depth else 0}")
        try:
            raw = await self.ask("plan_expand", prompt, "local")
            items = (first_json_object(str(raw), predicate=lambda d: "children" in d) or {}).get("children") or []
        except Exception:  # noqa: BLE001 - expansion is an extra; a bad reply just means no children
            log.warning("expansion reply unusable for %s", n.id, exc_info=True)
            return
        kids: list[Node] = []
        items = [it for it in (items if isinstance(items, list) else []) if not _MINOR.search(str((it or {}).get("question") or ""))] or (items if isinstance(items, list) else [])
        items = rank_items(items)
        for it in items:
            q = " ".join(str((it or {}).get("question") or "").split())[:P.MAX_QUESTION]
            if not q:
                continue
            kid = Node(f"{n.id}.{len(kids) + 1}", q, "lookup", [], str((it or {}).get("done_when") or f"an answer to: {q}")[:160],
                       parent=n.id, depth=n.depth + 1)
            if n.depth >= tree.max_depth or len(kids) >= room:
                kid.status, kid.note = P.SKIPPED, "depth limit reached" if n.depth >= tree.max_depth else "node limit reached"
            kids.append(kid)
        if not kids:
            return
        tree.nodes.extend(kids)
        live = [k.id for k in kids if k.status != P.SKIPPED]
        for dep in tree.nodes:   # merge steps that waited for the list now also wait for its items
            if dep.kind in ("compare", "compute") and n.id in dep.depends_on:
                dep.depends_on.extend(live)
        for k in kids:
            await self._emit(tree, k)
