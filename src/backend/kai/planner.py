"""Task tree (PI-61/62, SPEC-decompose DP-2/DP-3): break a question into sub-questions before searching.

`should_plan` is the gate (rules only: cheap questions never pay for a plan). `plan` asks the L tier for a `Tree`
(two tries), escalates to H1 once on evidence (bad JSON twice, a one-node "plan", a cycle) per ADR-008 D1, and returns
None when nobody produced a usable tree - the caller then runs the normal single-loop brain, never a made-up plan.

`Tree` is plain data (`to_dict`/`from_dict`) so a run row can persist it and the UI can show it."""
from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field

from .jsonx import first_json_object

log = logging.getLogger("kai.planner")

KINDS = ("resolve", "lookup", "tool", "compare", "compute")
WRITE_KINDS = ("action", "write", "send", "reply", "do")   # never a node: becomes `Tree.action` (PT-12)
_ACT_VERBS = (r"reply|respond|send|draft|write|forward|schedule|book|add|create|save|set|remind|cancel|delete|remove|move|"
              r"reschedule|accept|decline|invite|pay|mark|archive|label|unsubscribe|confirm|notify|tell|ask")
_ACT_START = re.compile(rf"(?i)^\W*(please\s+)?({_ACT_VERBS})\b")
_ACT_ASKED = re.compile(rf"(?i)\b({_ACT_VERBS})\b")


def wants_action(question: str, action: str) -> bool:
    """A prepared action is kept only when the user asked to do something and it reads as an instruction (live: a small model
    put its answer, 'I found the latest mail...', in "then" for a read-only question)."""
    return bool(action) and bool(_ACT_START.match(action)) and bool(_ACT_ASKED.search(question or ""))
TODO, RUNNING, DONE, EMPTY, FAILED, SKIPPED = "todo", "running", "done", "empty", "failed", "skipped"
EXPANDING = "expanding"   # AG-10: a resolve node whose children are being added; NOT finished, so merges wait for it
FINISHED = (DONE, EMPTY, FAILED, SKIPPED)
MAX_NODES, MAX_DEPTH, MAX_SECONDS, MAX_EXT_TOKENS = 8, 2, 150, 15000
MAX_QUESTION = 200

# ---------------------------------------------------------------- gate
_LISTY = re.compile(
    r"\b(trains?|buses|bus|flights?|hotels?|restaurants?|options?|compare|comparison|versus|vs\.?|cheapest|fastest|best|top \d+|"
    r"itinerary|step[- ]by[- ]step|plan a|schedules?|timetable|fares?|routes?|ways? to (?:go|reach|get)|how to (?:go|reach|get)|"
    r"travel|alternatives?|list of|pros and cons|ticket|tickets)\b", re.I)
_ROUTE = re.compile(r"\b(?:from\s+)?[a-z][\w.-]{2,}\s+(?:to|->|→)\s+[a-z][\w.-]{2,}\b|\bfrom\s+\w+.+\bto\s+\w+", re.I)
_SERVICE = re.compile(r"\b(service|services|options?|way|ways|trains?|buses|bus|flights?|cab|taxi|ferry|travel|reach|go)\b", re.I)
_NOT_PLACE = frozenset("how what want need going have able used back up down listen talk come get add send move switch reply write say "
                        "explain compare relate refer belong apply happen next close due".split())


def should_plan(question: str, history: str = "") -> bool:
    """Rules only. Plan for lists, comparisons, multi-option and route questions; never for chat, one-fact questions or commands."""
    q = (question or "").strip()
    if not q or q.startswith("/") or len(q.split()) < 3:
        return False
    if _LISTY.search(q):
        return True
    m = re.search(r"\b([a-z][\w.-]{2,})\s+to\s+([a-z][\w.-]{2,})\b", q, re.I)
    if m and not ({m.group(1).lower(), m.group(2).lower()} & _NOT_PLACE) and _SERVICE.search(q):
        return True
    return False


_RESOLVEISH = re.compile(r"(?i)^(which|what)\b(?!.*\b(price|prices|fare|fares|cost|time|times|timing|timings|schedule|duration|best|cheapest|fastest)\b)"
                         r".*\b(stations?|airports?|bus stands?|bus stations?|terminals?|ports?|variants?|models?|branches|locations?|roles?)\b")


# ---------------------------------------------------------------- data
@dataclass
class Node:
    id: str
    question: str
    kind: str = "lookup"
    depends_on: list[str] = field(default_factory=list)
    done_when: str = ""
    tools: list[str] = field(default_factory=list)   # a `tool` step: the READ tools it may use (TH-4)
    status: str = TODO
    finding: str = ""
    sources: list[dict] = field(default_factory=list)
    parent: str | None = None
    depth: int = 0
    note: str = ""            # why it was skipped / what went wrong, for the trace
    at: str = ""              # ISO time it finished (the progress card shows elapsed per step)

    @property
    def label(self) -> str:
        return ("↳ " if self.parent else "") + self.question


@dataclass
class Tree:
    goal: str
    nodes: list[Node] = field(default_factory=list)
    max_nodes: int = MAX_NODES
    max_depth: int = MAX_DEPTH
    action: str = ""   # PT-12: what to DO with the answer ("reply to that mail"); never run here - handed to the loop + approvals

    def get(self, nid: str) -> Node | None:
        return next((n for n in self.nodes if n.id == nid), None)

    def ready(self) -> list[Node]:
        """Todo nodes whose dependencies have all finished (an empty/failed/skipped dependency still unblocks: the node reports it)."""
        return [n for n in self.nodes if n.status == TODO and all((d := self.get(x)) is None or d.status in FINISHED for x in n.depends_on)]

    def finished(self) -> bool:
        return all(n.status in FINISHED for n in self.nodes)

    def progress(self) -> float:
        return (sum(1 for n in self.nodes if n.status in FINISHED) / len(self.nodes)) if self.nodes else 0.0

    def source_index(self) -> list[dict]:
        """Every distinct source URL across the nodes, numbered 1.. in node order (the numbers the answer cites)."""
        out: list[dict] = []
        for n in self.nodes:
            for s in n.sources:
                u = str(s.get("url") or "")
                if u and all(o["url"].rstrip("/") != u.rstrip("/") for o in out):
                    out.append({"n": len(out) + 1, "title": s.get("title") or "", "url": u})
        return out

    def cites(self, node: Node) -> str:
        idx = {o["url"].rstrip("/"): o["n"] for o in self.source_index()}
        return "".join(f"[{idx[str(s.get('url')).rstrip('/')]}]" for s in node.sources if str(s.get("url") or "").rstrip("/") in idx)

    def labels(self) -> list[str]:
        return [n.label for n in self.nodes]

    def to_dict(self) -> dict:
        return {"goal": self.goal, "max_nodes": self.max_nodes, "max_depth": self.max_depth, "nodes": [asdict(n) for n in self.nodes],
                "action": self.action}

    @classmethod
    def from_dict(cls, d: dict) -> Tree:
        return cls(d.get("goal", ""), [Node(**n) for n in d.get("nodes", [])], d.get("max_nodes", MAX_NODES), d.get("max_depth", MAX_DEPTH),
                   d.get("action", ""))


# ---------------------------------------------------------------- validation
class PlanError(ValueError):
    pass


def _json(raw: str) -> dict:
    """AG-14: the first JSON object with `nodes` (prose braces or a second object no longer break the plan)."""
    d = first_json_object(str(raw or ""), predicate=lambda x: "nodes" in x) or first_json_object(str(raw or ""))
    if d is None:
        raise PlanError("no JSON object")
    return d


def _acyclic(nodes: list[Node]) -> bool:
    deps = {n.id: list(n.depends_on) for n in nodes}
    state: dict[str, int] = {}

    def visit(i: str) -> bool:
        if state.get(i) == 1:
            return False
        if state.get(i) == 2:
            return True
        state[i] = 1
        ok = all(visit(d) for d in deps[i])
        state[i] = 2
        return ok
    return all(visit(i) for i in deps)


def parse_tree(raw: str, goal: str, *, min_nodes: int = 2, tools: dict | None = None) -> Tree:
    """Model reply -> a valid `Tree` or `PlanError`. Unknown kinds become `lookup`; every node gets a `done_when`. `tools` is the
    catalog a `tool` step may name (name -> description); unknown tools are dropped and a step left with none becomes a web `lookup`."""
    data = _json(raw)
    items = data.get("nodes")
    if not isinstance(items, list) or not items:
        raise PlanError("no nodes")
    # PT-12 (ADR-014 #3): plans only read. A write the user asked for travels as `then`; a small model that wrote it as a node
    # gets that node lifted out, so the tree runner never sees it.
    action = " ".join(str(data.get("then") or "").split())[:MAX_QUESTION]
    writes = [it for it in items if isinstance(it, dict) and str(it.get("kind") or "").lower() in WRITE_KINDS]
    if writes:
        action = action or " ".join(str(writes[-1].get("question") or "").split())[:MAX_QUESTION]
        gone = {str(it.get("id") or "") for it in writes}
        items = [{**it, "depends_on": [d for d in (it.get("depends_on") or []) if str(d) not in gone]} for it in items if it not in writes]
        if not items:
            raise PlanError("no nodes")
    if len(items) > MAX_NODES:
        raise PlanError(f"more than {MAX_NODES} nodes")
    nodes, ids = [], set()
    for it in items:
        if not isinstance(it, dict):
            raise PlanError("node is not an object")
        nid, q = str(it.get("id") or "").strip(), " ".join(str(it.get("question") or "").split())
        if not nid or nid in ids:
            raise PlanError(f"missing or duplicate id {nid!r}")
        if not q or len(q) > MAX_QUESTION:
            raise PlanError(f"bad question for {nid}")
        ids.add(nid)
        kind = str(it.get("kind") or "lookup").lower()
        if kind in ("lookup", "") and _RESOLVEISH.match(q):
            kind = "resolve"   # a small model labelled "which stations serve Kolkata" a lookup, so it never fanned out
        deps = [str(d) for d in (it.get("depends_on") or []) if isinstance(d, (str, int))]
        kind = kind if kind in KINDS else "lookup"
        chosen = [str(t) for t in (it.get("tools") or []) if isinstance(t, str) and t in (tools or {})][:4]
        if kind == "tool" and not chosen:
            kind = "lookup"   # no usable tool named (or none offered): the web is the fallback
        nodes.append(Node(nid, q, kind, deps, str(it.get("done_when") or f"an answer to: {q}")[:160], chosen if kind == "tool" else []))
    for n in nodes:
        if n.id in n.depends_on or any(d not in ids for d in n.depends_on):
            raise PlanError(f"bad dependency in {n.id}")
    if not _acyclic(nodes):
        raise PlanError("dependency cycle")
    if len(nodes) < min_nodes:
        raise PlanError("a one-node plan is no plan")
    _final_merge_waits_for_all(nodes)
    return Tree(goal, nodes, action=action if wants_action(goal, action) else "")


def _needs(nodes: list[Node], start: Node, target: str) -> bool:
    """True when `start` already (transitively) depends on `target`."""
    by = {n.id: n for n in nodes}
    seen, todo = set(), list(start.depends_on)
    while todo:
        i = todo.pop()
        if i == target:
            return True
        if i not in seen and i in by:
            seen.add(i)
            todo.extend(by[i].depends_on)
    return False


def _final_merge_waits_for_all(nodes: list[Node]) -> None:
    """The last merge step must wait for every other step, whatever the model wrote (a small model left the station
    list out of it, so stations found later were never merged). Skips steps that already depend on it (no cycles)."""
    merges = [n for n in nodes if n.kind in ("compare", "compute")]
    if not merges:
        return
    m = merges[-1]
    for x in nodes:
        if x is not m and x.id not in m.depends_on and not _needs(nodes, x, m.id):
            m.depends_on.append(x.id)


# ---------------------------------------------------------------- planning
async def plan(ask, question: str, context: str = "", tools: dict | None = None, brief: str = "") -> Tree | None:
    """`ask(kind, prompt, tier) -> str` (tier "local" | "claude"; async). Two L tries (the second told what was wrong),
    then one H1 try. None = no usable plan; the caller falls back to the plain loop. `tools` (name -> description) are the READ tools a
    `tool` step may use; `brief` is what is known about the user (profile, memory, goals)."""
    catalog = "".join(f"- {n}: {d}{chr(10)}" for n, d in (tools or {}).items())
    base = ((f"About the user (context):{chr(10)}{brief[:800]}{chr(10)}{chr(10)}" if brief else "")
            + (f"Conversation context:{chr(10)}{context[:1500]}{chr(10)}{chr(10)}" if context else "")
            + (f"Tools a `tool` step may use:{chr(10)}{catalog}{chr(10)}" if catalog else "") + f"Question: {question}")
    err = ""
    for tier, tries in (("local", 2), ("claude", 1)):
        for _ in range(tries):
            prompt = base + (f"{chr(10)}{chr(10)}Your last reply was rejected: {err}. Return only the JSON object." if err else "")
            try:
                return parse_tree(await ask("plan_tree", prompt, tier), question, tools=tools)
            except PlanError as e:
                err = str(e)
                log.info("plan rejected on %s: %s", tier, err)
            except Exception:  # noqa: BLE001 - model down / budget stop: try the next tier, then give up quietly
                log.warning("plan call failed on %s", tier, exc_info=True)
                err = err or "model unavailable"
                break
    return None
