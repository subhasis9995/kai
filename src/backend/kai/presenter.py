"""Presenter (ADR-013, SPEC-answerview AV-0/AV-3): decide how an assistant reply is drawn.

1. `extract_sources` pulls citations out of the text (no raw URL is ever shown to the user).
2. `pick_shape` -> plain | prose | structured | mixed | status (the user's explicit format wins).
3. `rules_view` builds blocks from the markdown with no model call (instant, in `_final`).
4. `smart_view` (L tier, in the background) may re-lay a long reply; every block must pass `grounded()`:
   the presenter reshapes, it never re-says.
Pure functions except `smart_view`, which calls the gateway `ask` it is given."""
from __future__ import annotations

import inspect
import json
import logging
import re
from urllib.parse import urlparse

from .answer_view import validate_block, validate_view

log = logging.getLogger("kai.presenter")

# ------------------------------------------------------------------ sources
_URL = re.compile(r"https?://[^\s<>()\[\]\"']+[^\s<>()\[\]\"'.,;:!?]")
_SRC_HEAD = re.compile(r"^\s*(?:\*\*)?(?:sources?|references|citations)(?:\*\*)?\s*:?\s*(?:\*\*)?\s*$", re.I)
_SRC_LINE = re.compile(r"^\s*(?:[-*]\s*)?\[?(\d{1,2})[\].)]\s*(.*)$")
_FRESH = re.compile(r"\(Source:\s*(\S+?),\s*fetched\s+([^)]+?)\)")
_MDLINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_CITE = re.compile(r"\[(\d{1,2})\]")


def host(url: str) -> str:
    try:
        h = urlparse(url).hostname or ""
    except ValueError:
        h = ""
    return h[4:] if h.startswith("www.") else h


def _src(n: int, title: str, url: str, **extra) -> dict:
    title = (title or "").strip(" -–|:") or host(url) or url
    return {"n": n, "title": title[:200], "url": url, "host": host(url), **extra}


def _parse_src_line(line: str):
    """'[1] Title - https://x' | '[1] Title (https://x)' | '1. Title https://x' -> (n, title, url) or None."""
    m = _SRC_LINE.match(line)
    if not m:
        return None
    n, rest = int(m.group(1)), m.group(2).strip()
    md = _MDLINK.search(rest)
    if md:
        return n, md.group(1), md.group(2)
    u = _URL.search(rest)
    if not u:
        return None
    title = (rest[:u.start()] + rest[u.end():]).replace("()", "").replace("<>", "").strip()
    title = re.sub(r"[\s\-–|:(]+$", "", title).strip()
    return n, title, u.group(0)


def _url_key(url: str) -> str:
    return re.sub(r"^https?://(www\.)?", "", str(url or "").strip().lower()).rstrip("/")


def extract_sources(text: str, sources: list | None = None, verified: set | None = None) -> tuple[str, list[dict]]:
    """(clean text, sources). Known `sources` (meta) keep their numbers; a trailing Sources block, a freshness
    '(Source: url, fetched ...)' line and bare URLs become numbered sources cited as [n]. Duplicate URLs share one n.

    `verified` (a set of `_url_key`s), when given, is every URL a tool really returned or opened this turn: a URL the model only WROTE
    (an invented 'course', 'paper' or video link) is dropped from the text and never becomes a source chip, and its [n] marker goes
    with it. None = provenance unknown for this path: nothing is filtered."""
    text = text or ""
    out: list[dict] = []
    by_url: dict[str, int] = {}
    renum: dict[int, int] = {}
    dropped: set[int] = set()

    def real(url) -> bool:
        return verified is None or _url_key(url) in verified

    def add(n, title, url, **extra):
        key = url.rstrip("/")
        if key in by_url:
            return by_url[key]
        used = {s["n"] for s in out}
        if n is None or n in used:
            n = max(used, default=0) + 1
        out.append(_src(n, title, url, **extra))
        by_url[key] = n
        return n

    for s in sources or []:
        if isinstance(s, dict) and re.match(r"https?://", str(s.get("url") or "")):
            n = s.get("n") if isinstance(s.get("n"), int) else None
            got = add(n, s.get("title", ""), s["url"])
            if n is not None and got != n:
                renum[n] = got

    lines = text.split("\n")
    cut = None
    for i in range(len(lines) - 1, -1, -1):
        if _SRC_HEAD.match(lines[i]):
            tail = [ln for ln in lines[i + 1:] if ln.strip()]
            if tail and all(_parse_src_line(ln) for ln in tail):
                cut = i
            break
    if cut is not None:
        for ln in lines[cut + 1:]:
            p = _parse_src_line(ln) if ln.strip() else None
            if p:
                n, title, url = p
                if not real(url):
                    dropped.add(n)
                    continue
                got = add(n, title, url)
                if got != n:
                    renum[n] = got
        text = "\n".join(lines[:cut]).rstrip()

    def fresh(m):
        if not re.match(r"https?://", m.group(1)):   # "(Source: web_search, ...)": a tool name, nothing to link
            return f"(fetched {m.group(2).strip()})"
        if not real(m.group(1)):
            return ""
        n = add(None, "", m.group(1), fetched=m.group(2).strip())
        return f"[{n}]"
    text = _FRESH.sub(fresh, text)

    if renum:
        text = _CITE.sub(lambda m: f"[{renum.get(int(m.group(1)), int(m.group(1)))}]", text)
    if dropped:   # the marker of a source nobody fetched, and the "Link:" label that pointed at it
        known = {s["n"] for s in out}
        text = _CITE.sub(lambda m: "" if int(m.group(1)) in dropped and int(m.group(1)) not in known else m.group(0), text)
        text = re.sub(r"\s*\bLinks?:\s*(?=\n|$)", "", text)
        text = re.sub(r"[ \t]+([.,;])", r"\1", text)

    # bare URLs in prose (not inside a markdown link or code) become citations
    def bare(m):
        s = m.start()
        if text[max(0, s - 2):s] == "](" or text[max(0, s - 1):s] == "<":
            return m.group(0)
        if not real(m.group(0)):
            return ""
        return f"[{add(None, '', m.group(0))}]"
    parts = re.split(r"(```.*?```|`[^`\n]*`|\[[^\]\n]*\]\([^)\s]*\))", text, flags=re.S)
    text = "".join(p if i % 2 else _URL.sub(bare, p) for i, p in enumerate(parts))
    text = re.sub(r"[ \t]+\n", "\n", text).strip()
    return text, sorted(out, key=lambda s: s["n"])


# -------------------------------------------------------------------- shape
DEDICATED = ("browser_run", "stock_review", "study_course", "delegate_job", "work", "review_id", "cards", "delegate_suggestion")
STATUS_KINDS = ("task", "tasklist", "proposal", "ask_location")
_FORCE = [
    ("text", r"\b(just|only|plain)\s+text\b|\bno (table|chart|card)s?\b|শুধু লেখা"),
    ("chart", r"\b(chart|graph|plot|visuali[sz]e)\b|চার্ট|গ্রাফ"),
    ("table", r"\b(table|tabular|tabulate)\b|টেবিল|সারণি"),
    ("compare", r"\b(compare|comparison|vs\.?|versus)\b|তুলনা"),
    ("steps", r"\b(step[- ]by[- ]step|steps)\b|ধাপে"),
    ("points", r"\b(bullet|points|pointwise|point[- ]wise|key points)\b|পয়েন্ট"),
    ("prose", r"\b(story|poem|essay|letter|speech|narrat\w*|tell me a)\b|গল্প|কবিতা|চিঠি|golpo|kobita"),
]
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_OL = re.compile(r"^\s*\d+[.)]\s+\S")
_UL = re.compile(r"^\s*[-*•]\s+\S")
_NUM = re.compile(r"(?<![\w.])[-+]?(?:[₹$€£]\s?)?\d[\d,]*(?:\.\d+)?%?")


def forced_format(question: str) -> str | None:
    q = (question or "").lower()
    for name, rx in _FORCE:
        if re.search(rx, q):
            return name
    return None


def pick_shape(text: str, meta: dict | None = None, kind: str = "text", question: str = "") -> str:
    meta = meta or {}
    if kind in STATUS_KINDS or any(meta.get(k) for k in DEDICATED) or meta.get("status") == "awaiting_review":
        return "status"
    t = (text or "").strip()
    force = forced_format(question)
    if force == "text":
        return "plain"
    if force == "prose":
        return "prose" if len(t) > 200 else "plain"
    lines = t.split("\n")
    structured = (sum(1 for ln in lines if _TABLE_ROW.match(ln)) >= 2 or sum(1 for ln in lines if _OL.match(ln)) >= 2
                  or sum(1 for ln in lines if _UL.match(ln)) >= 2 or "```" in t)
    if force in ("chart", "table", "compare", "steps", "points"):
        return "structured" if structured else "mixed"
    if len(t) < 200 and not structured:
        return "plain"
    paras = [p for p in re.split(r"\n\s*\n", t) if len(p.strip()) > 200 and not _TABLE_ROW.match(p.strip().split("\n")[0])]
    if structured:
        return "mixed" if len(paras) >= 2 else "structured"
    if len(_NUM.findall(t)) >= 4:
        return "mixed"
    return "prose" if len(t) > 600 else "plain"


# -------------------------------------------------------------------- rules
def _segments(text: str) -> list[tuple[str, object]]:
    """Markdown -> [(kind, payload)] with kinds heading|table|ol|ul|code|quote|math|para."""
    segs: list[tuple[str, object]] = []
    lines = text.split("\n")
    i = 0
    para: list[str] = []

    def flush():
        if para:
            segs.append(("para", "\n".join(para).strip()))
            para.clear()
    while i < len(lines):
        ln = lines[i]
        s = ln.strip()
        if s.startswith("```"):
            flush()
            lang = s[3:].strip()
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            segs.append(("code", (lang, "\n".join(body))))
            i += 1
            continue
        if s.startswith("$$"):
            flush()
            body = [s[2:]]
            if not (s.endswith("$$") and len(s) > 4):
                i += 1
                while i < len(lines) and "$$" not in lines[i]:
                    body.append(lines[i])
                    i += 1
                if i < len(lines):
                    body.append(lines[i].replace("$$", ""))
            segs.append(("math", "\n".join(body).replace("$$", "").strip()))
            i += 1
            continue
        if re.match(r"^#{1,6}\s+", s):
            flush()
            segs.append(("heading", (len(s) - len(s.lstrip("#")), re.sub(r"^#+\s+", "", s).strip("* "))))
            i += 1
            continue
        if _TABLE_ROW.match(ln):
            flush()
            rows = []
            while i < len(lines) and _TABLE_ROW.match(lines[i]):
                rows.append(lines[i])
                i += 1
            segs.append(("table", rows))
            continue
        for kind, rx in (("ol", _OL), ("ul", _UL)):
            if rx.match(ln):
                flush()
                items = []
                while i < len(lines) and (rx.match(lines[i]) or (items and lines[i].startswith(("  ", "\t")) and lines[i].strip())):
                    if rx.match(lines[i]):
                        items.append(re.sub(r"^\s*(?:\d+[.)]|[-*•])\s+", "", lines[i]).strip())
                    else:
                        items[-1] += "\n" + lines[i].strip()
                    i += 1
                segs.append((kind, items))
                break
        else:
            if s.startswith(">"):
                flush()
                q = []
                while i < len(lines) and lines[i].strip().startswith(">"):
                    q.append(lines[i].strip()[1:].strip())
                    i += 1
                segs.append(("quote", " ".join(q).strip()))
                continue
            if not s:
                flush()
            else:
                para.append(ln)
            i += 1
            continue
    flush()
    return segs


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _table_block(rows: list[str]):
    rows = [r for r in rows if not re.match(r"^\s*\|[\s:\-|]+\|\s*$", r)]
    if len(rows) < 2:
        return None
    cols = [_unmd(c) for c in _cells(rows[0])]
    return {"type": "table", "columns": cols, "rows": [[_unmd(c) for c in _cells(r)] for r in rows[1:]]}


def _unmd(s: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), s or "").strip()


def _step(item: str) -> dict:
    m = re.match(r"^\*\*(.+?)\*\*\s*[:\-–]?\s*(.*)$", item, re.S)
    if m:
        return {"title": m.group(1).strip().rstrip(":"), "detail": m.group(2).strip()}
    m = re.match(r"^([^:\n]{2,80}):\s+(.+)$", item, re.S)
    if m:
        return {"title": m.group(1).strip(), "detail": m.group(2).strip()}
    return {"title": item.strip()}


_SERIES = re.compile(r"^\**(?P<label>[^:*\n]{1,40}?)\**\s*[:\-–]\s*\**(?P<cur>[₹$€£])?\s?(?P<num>-?\d[\d,]*(?:\.\d+)?)\s*(?P<unit>%|cr|crore|lakh|bn|billion|million|mn|k|km|kg|°C)?(?![\w.])", re.I)
_TIMEY = re.compile(r"^(?:FY\s?)?\d{2,4}(?:[-–/]\d{2,4})?$|^(Q[1-4]|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)", re.I)


def series_chart(items: list[str]) -> dict | None:
    """'2023: 7.21%' x3+ with one unit -> a chart block (line for years/months, else bar). Numbers come from the text."""
    if len(items) < 3:
        return None
    rows = [_SERIES.match(re.sub(r"\s*\[\d+\]", "", x).strip()) for x in items]
    if not all(rows):
        return None
    units = {((m.group("cur") or "") + (m.group("unit") or "")).lower() for m in rows}
    if len(units) != 1:
        return None
    labels = [_unmd(m.group("label")).strip() for m in rows]
    vals = [float(m.group("num").replace(",", "")) for m in rows]
    unit = units.pop()
    kind = "line" if all(_TIMEY.match(lab) for lab in labels) else "bar"
    return {"type": "chart", "kind": kind, "labels": labels, "series": [{"name": unit or "value", "values": vals}], **({"unit": unit} if unit else {})}


_NOTE = re.compile(r"^(?:_)?(?:\*\*)?(note|tip|warning|caution|important|disclaimer)(?:\*\*)?\s*:\s*(.+?)_?$", re.I | re.S)
_FAIL = re.compile(r"^(sorry|i could not|i couldn't|could not|something failed|failed)\b", re.I)


def rules_view(text: str, shape: str, notes: list | None = None, question: str = "") -> dict | None:
    """Blocks from the markdown, no model call. plain/status -> None (the bubble shows `content`)."""
    if shape in ("plain", "status"):
        return None
    text = (text or "").strip()
    if not text:
        return None
    extra = [{"type": "callout", "tone": "info", "text": str(n)} for n in (notes or []) if str(n).strip()]
    if shape == "prose":
        sections, cur = [], {"text": ""}
        title = ""
        for kind, p in _segments(text):
            if kind == "heading":
                if not title and not sections and not cur["text"] and p[0] == 1:
                    title = p[1]
                    continue
                if cur["text"].strip():
                    sections.append(cur)
                cur = {"heading": p[1], "text": ""}
            else:
                cur["text"] += ("\n\n" if cur["text"] else "") + _render_md(kind, p)
        if cur["text"].strip():
            sections.append(cur)
        return validate_view([{"type": "prose", "title": title, "sections": sections}, *extra], shape="prose")
    blocks: list[dict] = []
    md: list[str] = []

    def flush():
        if md:
            blocks.append({"type": "markdown", "text": "\n\n".join(md)})
            md.clear()
    force = forced_format(question)
    for idx, (kind, p) in enumerate(_segments(text)):
        if kind == "para":
            m = _NOTE.match(p)
            if m:
                flush()
                tone = "warn" if m.group(1).lower() in ("warning", "caution", "important") else "tip" if m.group(1).lower() == "tip" else "info"
                blocks.append({"type": "callout", "tone": tone, "text": m.group(2).strip()})
            elif _FAIL.match(p):
                flush()
                blocks.append({"type": "callout", "tone": "error", "text": p})
            elif idx == 0 and len(p) <= 280 and "\n" not in p and not p.rstrip().endswith(":"):   # "... as follows:" is a lead-in
                blocks.append({"type": "headline", "text": p})
            else:
                md.append(p)
        elif kind == "heading":
            md.append("#" * min(max(p[0], 3), 4) + " " + p[1])
        elif kind == "table":
            b = _table_block(p)
            if b:
                flush()
                blocks.append(b)
            else:
                md.append("\n".join(p))
        elif kind == "ol":
            flush()
            chart = series_chart(p)
            if chart:
                blocks.append(chart)
            blocks.append({"type": "steps", "items": [_step(x) for x in p]})
        elif kind == "ul":
            flush()
            chart = series_chart(p) if force != "text" else None
            if chart:
                blocks.append(chart)
            if force == "steps":
                blocks.append({"type": "steps", "items": [_step(x) for x in p]})
            else:
                blocks.append({"type": "keypoints", "items": [{"text": x} for x in p]})
        elif kind == "code":
            flush()
            lang, body = p
            if lang.lower() == "mermaid":
                blocks.append({"type": "diagram", "mermaid": body})
            else:
                blocks.append({"type": "code", "lang": lang, "text": body})
        elif kind == "math":
            flush()
            blocks.append({"type": "math", "tex": p})
        elif kind == "quote":
            flush()
            blocks.append({"type": "quote", "text": p})
    flush()
    if not blocks:
        return None
    if len(blocks) == 1 and blocks[0]["type"] == "markdown" and not extra:
        return None   # nothing to shape: the bubble shows the text as it is
    return validate_view(blocks + extra, shape=shape)


def _render_md(kind: str, p) -> str:
    if kind == "para" or kind == "quote":
        return p if kind == "para" else "> " + p
    if kind == "ul":
        return "\n".join(f"- {x}" for x in p)
    if kind == "ol":
        return "\n".join(f"{i}. {x}" for i, x in enumerate(p, 1))
    if kind == "table":
        return "\n".join(p)
    if kind == "code":
        return f"```{p[0]}\n{p[1]}\n```"
    if kind == "math":
        return f"$${p}$$"
    return str(p)


# ---------------------------------------------------------------- grounding
_BN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def _numbers(s: str) -> set[str]:
    out = set()
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", (s or "").translate(_BN)):
        raw = m.group(0).replace(",", "")
        try:
            f = float(raw)
        except ValueError:
            continue
        out.add(format(f, "g"))
    return out


def _strings(b) -> list[str]:
    if isinstance(b, str):
        return [b]
    if isinstance(b, (int, float)) and not isinstance(b, bool):
        return [format(b, "g")]
    if isinstance(b, dict):
        return [s for k, v in b.items() if k not in ("type", "cite", "kind", "tone", "icon", "lang", "url", "maps_url", "src", "open", "highlight_col")
                for s in _strings(v)]
    if isinstance(b, list):
        return [s for v in b for s in _strings(v)]
    return []


def grounded(block: dict, corpus: str) -> bool:
    """Every number in the block occurs in the corpus (answer + tool results). Charts need >= 3 values."""
    have = _numbers(corpus)
    for s in _strings(block):
        if not _numbers(s) <= have:
            return False
    if block.get("type") == "chart":
        vals = [v for s in block.get("series", []) for v in s.get("values", [])]
        if len(vals) < 3 or any(format(float(v), "g") not in have for v in vals):
            return False
    return True


# -------------------------------------------------------------- smart (L)
SMART_MIN_CHARS = 600


def wants_smart(text: str, shape: str, question: str = "") -> bool:
    if shape in ("plain", "status", "prose"):
        return False
    t = text or ""
    return len(t) > SMART_MIN_CHARS or len(_NUM.findall(t)) >= 4 or forced_format(question) in ("chart", "table", "compare", "steps", "points")


def _json(s: str):
    s = (s or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object")
    return json.loads(s[i:j + 1])


RICH = ("chart", "stats", "compare", "timeline", "list", "choices", "checklist", "followups", "table", "steps", "place")


async def smart_view(ask, question: str, text: str, shape: str, corpus: str = "", ref: str = "",
                     baseline: dict | None = None) -> dict | None:
    """One L-tier call (feature `present`), one retry on bad output; every block must pass `grounded`.
    The result replaces the rules view (`baseline`) only when it adds a richer block the rules did not find."""
    force = forced_format(question)
    prompt = (f"User question:\n{(question or '')[:1500]}\n\n"
              + (f"The user asked for this format: {force}. Use it, or return markdown only.\n\n" if force else "")
              + f"Reply shape: {shape}\n\nAnswer to lay out (keep [n] citation markers):\n<<<\n{text[:9000]}\n>>>")
    corpus = f"{text}\n{corpus}"
    err = ""
    for attempt in range(2):
        try:
            r = ask("present", prompt + (f"\n\nYour last output was invalid: {err}. Return only the JSON object." if err else ""),
                    tier="local", feature="present", ref=f"{ref}:{attempt}", fallback=False)
            r = await r if inspect.isawaitable(r) else r
            data = _json(getattr(r, "text", r))
        except (ValueError, json.JSONDecodeError) as e:
            err = str(e)[:200]
            continue
        except Exception as e:  # noqa: BLE001 - layout is cosmetic: a provider error keeps the rules view
            log.info("smart view skipped: %s", getattr(e, "code", e))
            return None
        blocks = []
        for b in data.get("blocks") or []:
            fixed = validate_block(b)
            if fixed and grounded(fixed, corpus):
                blocks.append(fixed)
        if not blocks or all(b["type"] == "markdown" for b in blocks):
            return None
        if not _covers(blocks, text):
            return None
        have = {b["type"] for b in (baseline or {}).get("blocks", [])}
        if not ({b["type"] for b in blocks} & set(RICH)) - have:
            return None   # nothing new over the instant rules layout: keep it
        return validate_view(blocks, by="local", shape=data.get("shape") or shape)
    return None


def _covers(blocks: list[dict], text: str) -> bool:
    """The layout must not silently drop most of the answer: >= 60% of the answer's words are still shown."""
    words = set(re.findall(r"\w{4,}", text.lower()))
    if not words:
        return True
    shown = set(re.findall(r"\w{4,}", " ".join(_strings(blocks)).lower()))
    return len(words & shown) / len(words) >= 0.75


def present(content: str, meta: dict | None, kind: str = "text", question: str = "") -> tuple[str, dict]:
    """Rules step for `_final`: returns (clean content, meta with `sources` and maybe `view`). Never raises."""
    base = dict(meta or {})
    seen = base.pop("verified_urls", None)   # URLs a tool really returned this turn (set by the tool-calling path only)
    verified = {_url_key(u) for u in seen} if seen is not None else None
    try:
        out = dict(base)
        clean, sources = extract_sources(content, base.get("sources"), verified)
        if sources:
            out["sources"] = sources
        shape = pick_shape(clean, out, kind, question)
        view = rules_view(clean, shape, out.get("notes"), question)
        if view:
            out["view"] = view
        if view or wants_smart(clean, shape, question):
            out["shape"] = shape
        return clean, out
    except Exception:  # noqa: BLE001 - presentation must never lose a reply
        log.warning("presenter failed", exc_info=True)
        return content, base
