"""Pure parts of the research pipeline (R-3 / PR-06): plan parsing and fallback, evidence notes, the grounding guard, confidence, markdown.

Nothing here calls a model or the network except `UnitResearcher`, which takes its search / fetch / llm as arguments."""
from __future__ import annotations

import datetime
import logging
import re
from collections.abc import Awaitable, Callable

from .. import prompts
from ..answer_view import validate_block
from ..study.llm import Meter, StudyLLM, extract_json
from ..study.research import _norm_url, about_subject, rank_source, recency_bonus
from ..study.scope import _INJECT
from ..taint import wrap_untrusted

log = logging.getLogger("kai.research")
Search = Callable[[list], Awaitable[list]]        # queries -> [{url, title, body}]
Fetch = Callable[[str], Awaitable[str]]           # url -> readable text ('' when it cannot be read)
PAGE_CHARS, MAX_NOTES_PER_UNIT = 12000, 12   # PR-03: 5000 chars was mostly page chrome on docs sites

LENS_GUIDANCE = {
    "market": "competitor and market analysis: who the players are, positioning and features, pricing, customers, market size and growth, strengths and weaknesses (SWOT), trends, risks and opportunities. Include a section that compares the main players side by side.",
    "academic": "PhD-style review: definitions and theory, key literature and landmark papers, methods used, main findings, where studies disagree, open problems and research gaps, and a section on how the evidence was weighed.",
    "explainer": "everything a newcomer needs: what it is, history and background, how it works, the main parts or players, economics and impact, risks and criticism, common misconceptions, where it is heading, and what to read or do next.",
}
# fallback outline when no model can plan: (section title, goal, question templates with {t} = topic)
FALLBACK = {
    "market": [
        ("Market overview", "Size, growth and structure of the market", ["{t} market size and growth {y}", "{t} industry structure and key trends"]),
        ("Main players", "Who competes and how they position themselves", ["{t} top competitors and market share", "{t} competitor comparison features"]),
        ("Pricing and business models", "How players charge and make money", ["{t} pricing plans comparison", "{t} business model revenue"]),
        ("Strengths, weaknesses, risks", "SWOT and risks", ["{t} strengths and weaknesses", "{t} risks regulation threats"]),
    ],
    "academic": [
        ("Background and definitions", "Core concepts and theory", ["{t} definition and theoretical background", "{t} history of the field"]),
        ("State of the literature", "Landmark and recent work", ["{t} key papers literature review", "{t} state of the art {y}"]),
        ("Methods and findings", "How it is studied and what was found", ["{t} research methods used", "{t} main empirical findings"]),
        ("Disagreements and gaps", "Where evidence conflicts and what is open", ["{t} criticism and conflicting results", "{t} open problems research gaps"]),
    ],
    "explainer": [
        ("What it is", "Definition, scope and background", ["what is {t} explained", "{t} history and background"]),
        ("How it works", "Mechanism and main parts", ["how {t} works in detail", "{t} key components"]),
        ("Why it matters", "Impact, economics and use", ["{t} impact and use cases", "{t} economics cost benefits"]),
        ("Risks, criticism, future", "Problems and direction", ["{t} risks criticism misconceptions", "{t} future outlook {y}"]),
    ],
}
SECTION_BLOCKS = ("keypoints", "table", "stats", "chart", "compare", "timeline", "callout", "markdown", "diagram", "quote")
_NUM_BLOCKS = ("table", "stats", "chart", "compare", "headline")           # a bad number drops the block (table/stats: the row or item)
_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_CITE_MARK = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]")


# ---- plan --------------------------------------------------------------------------------------------------------------
def _q(v) -> str:
    return " ".join(str(v or "").split())[:240]


def fallback_plan(topic: str, lens: str, max_questions: int, year: int | None = None) -> dict:
    y = year or datetime.date.today().year
    sections, left = [], max_questions
    for title, goal, qs in FALLBACK.get(lens, FALLBACK["explainer"]):
        take = [q.format(t=topic, y=y) for q in qs][: max(0, left)]
        if take:
            sections.append({"title": title, "goal": goal, "questions": take})
            left -= len(take)
    return {"title": f"Research report: {topic}", "sections": sections}


def parse_plan(text: str, max_questions: int) -> dict | None:
    d = extract_json(text)
    if not isinstance(d, dict) or not isinstance(d.get("sections"), list):
        return None
    sections, total = [], 0
    for s in d["sections"][:7]:
        if not isinstance(s, dict) or not isinstance(s.get("questions"), list):
            continue
        qs = []
        for q in s["questions"]:
            q = _q(q)
            if len(q) >= 8 and not _INJECT.search(q) and q.lower() not in (x.lower() for x in qs):
                qs.append(q)
        qs = qs[: max(0, min(4, max_questions - total))]
        title = _q(s.get("title"))[:120]
        if not title or not qs:
            continue
        sections.append({"title": title, "goal": _q(s.get("goal"))[:300], "questions": qs})
        total += len(qs)
    if len(sections) < 2 or total < 3:
        return None
    return {"title": _q(d.get("title"))[:160], "sections": sections}


def build_units(plan: dict, start: int = 1, sec_start: int = 1) -> tuple[list[dict], list[dict]]:
    """plan -> (outline, units). Ids are stable strings (`s1`, `u1`) so a stored report keeps its references."""
    outline, units, u, s = [], [], start, sec_start
    for sec in plan["sections"]:
        ids = []
        for q in sec["questions"]:
            units.append({"id": f"u{u}", "question": q, "section": f"s{s}", "status": "todo", "sources": 0, "notes": 0})
            ids.append(f"u{u}")
            u += 1
        outline.append({"id": f"s{s}", "title": sec["title"], "goal": sec.get("goal", ""), "units": ids})
        s += 1
    return outline, units


def parse_gaps(text: str, n_sections: int, max_new: int) -> list[dict] | None:
    d = extract_json(text)
    items = d.get("gaps") if isinstance(d, dict) else d if isinstance(d, list) else None
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            sec = int(it.get("section"))
        except (TypeError, ValueError):
            continue
        q = _q(it.get("question"))
        if 1 <= sec <= n_sections and len(q) >= 8 and not _INJECT.search(q):
            out.append({"section": sec, "question": q})
    return out[:max_new]


def parse_deepen(text: str, n_sections: int, max_new: int) -> list[dict] | None:
    d = extract_json(text)
    items = d.get("questions") if isinstance(d, dict) else d if isinstance(d, list) else None
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        q = _q(it.get("question"))
        if len(q) < 8 or _INJECT.search(q):
            continue
        try:
            sec = int(it["section"]) if it.get("section") is not None else None
        except (TypeError, ValueError):
            sec = None
        if sec is not None and not 1 <= sec <= n_sections:
            sec = None
        out.append({"section": sec, "section_title": _q(it.get("section_title"))[:120] or "Additional findings", "question": q})
    return out[:max_new] or None


# ---- evidence ----------------------------------------------------------------------------------------------------------
def parse_notes(text: str, n_pages: int) -> list[dict] | None:
    d = extract_json(text)
    items = d.get("notes") if isinstance(d, dict) else d if isinstance(d, list) else None
    if not isinstance(items, list):
        return None
    out, seen = [], set()
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            s = int(it.get("s"))
        except (TypeError, ValueError):
            continue
        t = " ".join(str(it.get("text") or "").split())[:600]
        key = re.sub(r"\W+", " ", t.lower()).strip()
        if not (1 <= s <= n_pages) or len(t) < 20 or key in seen or _INJECT.search(t):
            continue
        seen.add(key)
        kind = str(it.get("kind") or "fact").lower()
        out.append({"s": s, "text": t, "kind": kind if kind in ("fact", "figure", "definition", "claim", "caveat") else "fact"})
    return out[:MAX_NOTES_PER_UNIT] or None


def render_notes(notes: list[dict]) -> str:
    return "\n".join(f"[{n['n']}] ({n['kind']}) {n['text']}" for n in notes) or "(no notes were found)"


class UnitResearcher:
    """One research question: search, rank, read, take cited notes. Sources are numbered per report by the store, so `[n]` means the same page everywhere."""

    def __init__(self, llm: StudyLLM, search: Search, fetch: Fetch, store, clock=datetime.date.today):
        self.llm, self.search, self.fetch, self.store, self.clock = llm, search, fetch, store, clock

    @staticmethod
    def thin_notes(notes: list | None, n_pages: int) -> bool:
        """Evidence that the local model under-read the pages (ADR-008 D1: start at L, escalate on evidence). PR-03: thin local
        notes were the main reason sections came out as bare bullet lists, because the guard had nothing to keep."""
        return n_pages >= 2 and len(notes or []) < max(2, n_pages // 2 + 1)

    def queries(self, topic: str, question: str, lens: str) -> list[str]:
        y = self.clock().year
        qs = [question, f"{topic} {question}"[:200], f"{question} {y}" if lens == "market" else f"{question} explained"]
        return list(dict.fromkeys(q.strip() for q in qs if q.strip()))

    async def run(self, rid: str, unit: dict, topic: str, lens: str, pages_per_unit: int, meter: Meter | None = None) -> dict:
        try:
            rows = await self.search(self.queries(topic, unit["question"], lens))
        except Exception as e:  # noqa: BLE001 - a failing search is an empty unit; thin coverage is reported, not raised
            log.warning("research search failed: %s", type(e).__name__)
            rows = []
        seen, found, year = set(), [], self.clock().year
        for r in rows or []:
            u = _norm_url(str(r.get("url") or ""))
            if not u.startswith(("http://", "https://")) or u in seen:
                continue
            seen.add(u)
            title, body = " ".join(str(r.get("title") or "").split())[:200], " ".join(str(r.get("body") or "").split())[:400]
            if about_subject(topic, title, body) or about_subject(unit["question"], title, body):
                found.append({"url": str(r["url"]), "title": title, "body": body})
        found.sort(key=lambda f: -(rank_source(f["url"])[1] * 3 + recency_bonus(f["url"], f["title"], year)))
        pages = []
        for f in found:
            if len(pages) >= pages_per_unit:
                break
            try:
                text = (await self.fetch(f["url"]) or "")[:PAGE_CHARS]
            except Exception as e:  # noqa: BLE001
                log.info("research page skipped (%s): %s", type(e).__name__, f["url"])
                continue
            if len(text) >= 80:
                pages.append({**f, "text": text})
        if not pages:
            return {"sources": 0, "notes": 0}
        blob = "\n\n".join(wrap_untrusted(f"page {i}: {p['title'] or p['url']}", p["text"]).replace("<<<UNTRUSTED", f"<<<UNTRUSTED #{i}", 1) for i, p in enumerate(pages, 1))
        prompt = prompts.render(prompts.load("research.notes"), topic=topic, question=unit["question"], pages=blob)
        parse = lambda t: parse_notes(t, len(pages))   # noqa: E731
        notes, tier = await self.llm.ask_json("research_notes", prompt, parse, tiers=("local", "claude"), ref=rid, meter=meter)
        if tier == "local" and self.thin_notes(notes, len(pages)):
            better, _ = await self.llm.ask_json("research_notes", prompt, parse, tiers=("claude",), tries=1, ref=rid, meter=meter)
            if better and len(better) > len(notes or []):
                notes = better
        if not notes:
            return {"sources": len(pages), "notes": 0}
        nums = {}
        for i, p in enumerate(pages, 1):
            trust, _ = rank_source(p["url"])
            nums[i] = self.store.add_source(rid, p["url"], p["title"], trust=trust, text=p["text"])
        for n in notes:
            self.store.add_note(rid, unit["id"], nums[n["s"]], n["text"], kind=n["kind"])
        return {"sources": len({nums[n["s"]] for n in notes}), "notes": len(notes)}


# ---- grounding guard ---------------------------------------------------------------------------------------------------
def _digits(tok: str) -> str:
    return tok.replace(",", "").rstrip(".")


def _scan_text(block: dict) -> str:
    """The text of a block that a reader could take as a claim, without source markers."""
    parts: list[str] = []

    def walk(v):
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, dict):
            for k, x in v.items():
                if k not in ("type", "cite", "kind", "mermaid", "tone", "unit", "icon"):
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk({k: v for k, v in block.items() if k != "type"})
    return _CITE_MARK.sub("", " ".join(parts))


def _canon(tok: str) -> str:
    """One spelling per value: '1,200' == '1200', '12.50' == '12.5', '3.0' == '3'."""
    d = _digits(tok)
    if "." in d:
        d = d.rstrip("0").rstrip(".")
    return d.lstrip("0") or "0"


def _evidence_numbers(evidence: str) -> set[str]:
    return {_canon(t) for t in _NUM.findall(evidence)}


def _bad_numbers(text: str, evidence) -> list[str]:
    """Numbers (2+ digits) in `text` that no note states. Whole tokens only: '20' is not supported by '2024' (PR-03)."""
    have = evidence if isinstance(evidence, set) else _evidence_numbers(evidence)
    bad = []
    for tok in _NUM.findall(text):
        d = _digits(tok)
        if len(d.replace(".", "")) < 2:
            continue
        if _canon(tok) not in have:
            bad.append(tok)
    return bad


def _chart_numbers(b: dict, evidence) -> bool:
    have = evidence if isinstance(evidence, set) else _evidence_numbers(evidence)
    for s in b.get("series") or []:
        for v in s.get("values") or []:
            txt = _digits(f"{v:g}") if isinstance(v, (int, float)) else ""
            if txt and len(txt.replace(".", "")) >= 2 and _canon(txt) not in have:
                return False
    return True


def _clean_cites(cite, valid: set[int]) -> list[int]:
    return [n for n in (cite or []) if n in valid]


def _lift(text: str, cite, valid: set[int]) -> tuple[str, list[int]]:
    """Inline [n] marks of an item move into its `cite` list, so a source chip is drawn once, not once for the mark and once for the list."""
    marks = {int(x) for m in _CITE_MARK.finditer(text) for x in re.split(r"\s*,\s*", m.group(1))}
    clean = re.sub(r"[ \t]+([.,;:!?])", r"\1", _CITE_MARK.sub("", text)).strip()
    return clean, sorted((set(cite or []) | marks) & valid)


def _strip_marks(text: str, valid: set[int]) -> str:
    def fix(m):
        keep = [n for n in (int(x) for x in re.split(r"\s*,\s*", m.group(1))) if n in valid]
        return f"[{', '.join(map(str, keep))}]" if keep else ""
    return re.sub(r"[ \t]+([.,;:!?])", r"\1", _CITE_MARK.sub(fix, text)).strip()


def guard_blocks(blocks, notes: list[dict], allowed: tuple = SECTION_BLOCKS) -> tuple[list[dict], int]:
    """Keep only what the notes support. Returns (blocks, dropped count).

    Every number (2+ digits) in a table, stats, chart or compare block must occur in a note of this section, or the block goes. In
    keypoints / timeline items and prose, the item or sentence with an unsupported number goes. Source marks that name no source of this
    section are removed. Unknown block types are not allowed in a section."""
    evidence = _evidence_numbers(_CITE_MARK.sub("", " ".join(n["text"] for n in notes)))
    valid = {n["n"] for n in notes}
    out, dropped = [], 0
    for raw in blocks or []:
        t = raw.get("type") if isinstance(raw, dict) else None
        if t not in allowed:
            dropped += 1 if raw else 0
            continue
        b = validate_block(raw)
        if b is None:
            dropped += 1
            continue
        if t == "table":   # PR-03: drop the unsupported rows, keep the table while any row survives
            rows = [row for row in b["rows"] if not _bad_numbers(_scan_text({"x": row}), evidence)]
            dropped += len(b["rows"]) - len(rows)
            if not rows:
                continue
            b = {**b, "rows": rows}
        elif t == "stats":
            items = [i for i in b["items"] if not _bad_numbers(_scan_text({"x": i}), evidence)]
            dropped += len(b["items"]) - len(items)
            if not items:
                continue
            b = {**b, "items": items}
        elif t in _NUM_BLOCKS and (_bad_numbers(_scan_text(b), evidence) or (t == "chart" and not _chart_numbers(b, evidence))):
            dropped += 1
            continue
        if t in ("keypoints", "timeline"):
            kept = []
            for it in b["items"]:
                if _bad_numbers(_scan_text({"x": it}), evidence):
                    dropped += 1
                    continue
                if t == "keypoints":
                    text, cite = _lift(it["text"], it.get("cite"), valid)
                    it = {**it, "text": text, "cite": cite}
                else:
                    title, cite = _lift(it["title"], it.get("cite"), valid)
                    detail, cite = _lift(it.get("detail") or "", cite, valid)
                    it = {**it, "title": title, "cite": cite, **({"detail": detail} if detail else {})}
                kept.append(it)
            if not kept:
                continue
            b = {**b, "items": kept}
        elif t == "markdown":
            sentences = re.split(r"(?<=[.!?])\s+", b["text"])
            keep = [s for s in sentences if not _bad_numbers(_CITE_MARK.sub("", s), evidence)]
            dropped += len(sentences) - len(keep)
            if not keep:
                continue
            b = {**b, "text": _strip_marks(" ".join(keep), valid)}
        elif t == "headline":
            text, cite = _lift(b["text"], b.get("cite"), valid)
            b = {**b, "text": text, "cite": cite}
        elif t == "callout":
            b = {**b, "text": _strip_marks(b["text"], valid)}
        elif t == "quote":
            b = {**b, "cite": _clean_cites(b.get("cite"), valid)}
        out.append(b)
    return out, dropped


def cited_numbers(blocks: list[dict]) -> set[int]:
    got: set[int] = set()

    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if k == "cite" and isinstance(x, list):
                    got.update(n for n in x if isinstance(n, int))
                elif isinstance(x, str):
                    for m in _CITE_MARK.finditer(x):
                        got.update(int(p) for p in re.split(r"\s*,\s*", m.group(1)))
                else:
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(blocks)
    return got


def confidence(blocks: list[dict], sources: dict[int, dict]) -> str:
    """high: three sources, or two with an official / paper one. medium: two sources or one official. low: anything else, including no citation."""
    ns = [n for n in cited_numbers(blocks) if n in sources]
    trusted = any(sources[n]["trust"] in ("official", "paper") for n in ns)
    if len(ns) >= 3 or (len(ns) >= 2 and trusted):
        return "high"
    return "medium" if len(ns) >= 2 or (ns and trusted) else "low"


# ---- retrieval for follow-up questions -----------------------------------------------------------------------------------
_STOPWORDS = frozenset("the a an of to in on for and or is are was were be been it this that what which who how why when where with about from by as at do does did can could should would will".split())


def _terms(s: str) -> set[str]:
    return {w for w in re.findall(r"[\w+#]+", s.lower()) if len(w) > 2 and w not in _STOPWORDS}


def top_notes(notes: list[dict], question: str, k: int = 12) -> tuple[list[dict], float]:
    """The notes that share the most distinctive words with the question, and the share of the question's words they cover."""
    q = _terms(question)
    if not q:
        return [], 0.0
    scored = sorted(((len(q & _terms(n["text"])), n) for n in notes), key=lambda x: -x[0])
    best = [n for s, n in scored if s > 0][:k]
    covered = set().union(*(q & _terms(n["text"]) for n in best)) if best else set()
    return best, len(covered) / len(q)


# ---- markdown ----------------------------------------------------------------------------------------------------------
def _cites(c) -> str:
    return (" " + "".join(f"[{n}]" for n in c)) if c else ""


def block_markdown(b: dict) -> str:
    t = b["type"]
    if t == "headline":
        return f"**{b['text']}**" + _cites(b.get("cite"))
    if t == "keypoints":
        return "\n".join(f"- {i['text']}{_cites(i.get('cite'))}" for i in b["items"])
    if t == "table":
        head = "| " + " | ".join(b["columns"]) + " |\n|" + "---|" * len(b["columns"])
        body = "\n".join("| " + " | ".join(str(c) for c in r) + " |" for r in b["rows"])
        return f"{head}\n{body}" + (f"\n\n*{b['caption']}*" if b.get("caption") else "")
    if t == "stats":
        return "\n".join(f"- **{i['label']}:** {i['value']}" for i in b["items"])
    if t == "chart":
        labels = b["labels"]
        head = "| | " + " | ".join(str(x) for x in labels) + " |\n|---|" + "---|" * len(labels)
        rows = "\n".join(f"| {s['name']} | " + " | ".join(f"{v:g}" for v in s["values"]) + " |" for s in b["series"])
        return f"{head}\n{rows}" + (f"\n\n*{b['caption']}*" if b.get("caption") else "")
    if t == "compare":
        return "\n\n".join(f"**{o['name']}**\n" + "\n".join([f"- + {p}" for p in o["pros"]] + [f"- - {c}" for c in o["cons"]]) + (f"\n\n*{o['verdict']}*" if o.get("verdict") else "")
                           for o in b["options"])
    if t == "timeline":
        return "\n".join(f"- **{i['date']}** {i['title']}" + (f": {i['detail']}" if i.get("detail") else "") + _cites(i.get("cite")) for i in b["items"])
    if t == "callout":
        return f"> **{b['tone'].title()}:** {b['text']}"
    if t == "quote":
        return f"> {b['text']}" + (f" - {b['who']}" if b.get("who") else "") + _cites(b.get("cite"))
    if t == "diagram":
        return f"```mermaid\n{b['mermaid']}\n```" + (f"\n*{b['caption']}*" if b.get("caption") else "")
    return str(b.get("text", ""))


def to_markdown(report: dict) -> str:
    out = [f"# {report.get('title') or 'Research report'}", ""]
    if report.get("summary"):
        out += ["## Executive summary", "", *[block_markdown(b) + "\n" for b in report["summary"]]]
    for s in report.get("sections", []):
        out += [f"## {s['title']}", "", f"*Confidence: {s.get('confidence', 'low')}*", "", *[block_markdown(b) + "\n" for b in s["blocks"]]]
    if report.get("limitations"):
        out += ["## Limitations", "", *[f"- {x}" for x in report["limitations"]], ""]
    if report.get("sources"):
        out += ["## References", "", *[f"{s['n']}. [{s.get('title') or s['url']}]({s['url']})" for s in report["sources"]], ""]
    return "\n".join(out).strip() + "\n"
