"""Lesson assets (PST-41, PST-42, PST-43 / ST-6, ST-7, ST-8): check diagrams, run code samples, make pictures. None of it can fail a lesson.

- Diagrams are Mermaid text. They are checked in code (allowed types, size, no scripts, links, HTML or init directives, balanced brackets); a bad one
  is repaired once by the model, else replaced by a numbered `steps` block built from its labels, else dropped.
- Python and JavaScript samples run in the sandbox through an injected `runner(lang, code)`. A static deny-list keeps network, files, processes and
  input out first. A failing sample is repaired once; if it still fails it is marked `failed` ("not verified"), never shown as working.
- Pictures are made only when images are on and the budget allows; the file is checked and stored under the course folder and served by the study API.
Every model call is metered; a spending-limit stop propagates so the course can end cleanly."""
import logging
import re
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import urlparse

from .. import prompts
from ..errors import AppError, BudgetStop
from ..taint import wrap_untrusted
from . import settings
from .llm import Meter, StudyLLM, extract_json, tiers_for

log = logging.getLogger("kai.study")
Runner = Callable[[str, str], Awaitable[dict]]           # (lang, code) -> {"ok", "stdout", "stderr"}
Imager = Callable[[str], Awaitable[bytes | None]]         # prompt -> image bytes
PageImage = Callable[[str], Awaitable[bytes | None]]      # page url -> the page's own picture (og:image), checked by the caller
ALLOWED_DIAGRAMS = ("flowchart", "graph", "sequenceDiagram", "classDiagram", "stateDiagram-v2", "stateDiagram", "erDiagram", "timeline", "mindmap",
                    "architecture-beta", "block-beta")
MAX_DIAGRAM_CHARS, MAX_DIAGRAM_LINES, MAX_CODE_LINES, MAX_OUTPUT, MAX_IMAGE_BYTES = 7000, 90, 60, 2000, 3_000_000
MAX_FLOW_NODES = 40   # PR-06: real architecture diagrams need more than 15-25 boxes
DEFAULT_STYLE = "clean flat vector illustration, soft colors, simple shapes, no text or letters in the image"
_ARROWS = re.compile(r"<\|?(?:--|\.\.)|(?:--|\.\.)\|?>|<-->|<--|--x|--o|<\|--|\.\.\|>")
# PR-06: `click`/`href`/`callback` are refused as statements; inside labels only real hazards are refused, so "Script runner" or
# "Callback queue" are fine labels. <br/> is the one HTML tag allowed (a second line in a label). Init directives stay refused.
_BAD_STATEMENT = re.compile(r"(?im)^\s*(click|href|callback)\b")
_BAD_DIAGRAM = re.compile(r"(?i)javascript:|data:text|\bon(?:error|load|click|mouseover)\s*=|%%\{|<\s*/?(?!br\s*/?>)[a-z!]|&lt;|&#")
_QUOTED = re.compile(r'"[^"\n]*"')
_FLOW_KEYWORDS = {"subgraph", "end", "classDef", "class", "style", "linkStyle", "direction"}
LANG = {"python": "python", "py": "python", "python3": "python", "javascript": "javascript", "js": "javascript", "node": "javascript", "nodejs": "javascript"}
_PY_DENY = re.compile(r"\b(import\s+(socket|requests|urllib|http|httpx|aiohttp|ftplib|smtplib|subprocess|os|sys|shutil|ctypes|pty|multiprocessing|pathlib|tempfile|glob|pickle|webbrowser)\b|"
                      r"from\s+(socket|requests|urllib|http|httpx|aiohttp|ftplib|smtplib|subprocess|os|sys|shutil|ctypes|pty|multiprocessing|pathlib|tempfile|glob|pickle)\b|"
                      r"open\s*\(|input\s*\(|__import__|eval\s*\(|exec\s*\(|compile\s*\(|globals\s*\(|getattr\s*\()")
_JS_DENY = re.compile(r"\b(require\s*\(|import\s+.*\bfrom\b|import\s*\(|fetch\s*\(|XMLHttpRequest|WebSocket|child_process|process\.|eval\s*\(|Function\s*\(|readFile|writeFile|"
                      r"prompt\s*\(|localStorage|document\.|window\.)")


# ---- diagrams ----------------------------------------------------------------------------------------------------

def check_mermaid(src: str) -> tuple[bool, str]:
    """(ok, why not). Syntax is the browser renderer's business; this keeps hostile or oversized text out."""
    t = (src or "").strip()
    if not t:
        return False, "empty diagram"
    if len(t) > MAX_DIAGRAM_CHARS or t.count("\n") + 1 > MAX_DIAGRAM_LINES:
        return False, "diagram is too large"
    first = t.split("\n", 1)[0].strip()
    if not any(first == a or first.startswith(a + " ") or first.startswith(a + "\t") for a in ALLOWED_DIAGRAMS):
        return False, f"unsupported diagram type {first[:30]!r}"
    if _BAD_STATEMENT.search(t) or _BAD_DIAGRAM.search(_ARROWS.sub(" ", t)):
        return False, "diagram contains a link, script, HTML or directive"
    bare = _QUOTED.sub('""', t)                    # brackets inside quoted labels are text, not shape syntax
    for o, c in ("[]", "()", "{}"):
        if bare.count(o) != bare.count(c):
            return False, f"unbalanced {o}{c}"
    if first.startswith(("flowchart", "graph")):
        ids = set(re.findall(r"(?m)^\s*([A-Za-z_]\w*)\s*(?:[\[\(\{]|-->|---|-\.|==)", bare)) - _FLOW_KEYWORDS
        if len(ids) > MAX_FLOW_NODES:
            return False, "too many nodes"
    return True, ""


def steps_from_mermaid(src: str) -> list[dict]:
    """Plain steps out of a diagram's labels (flowchart nodes in order, or sequence messages) for when the diagram cannot be drawn."""
    items, seen = [], set()
    if re.match(r"\s*sequenceDiagram", src or ""):
        items.extend({"title": f"{m.group(1)} to {m.group(2)}", "detail": m.group(3).strip()[:200]}
                     for m in re.finditer(r"(?m)^\s*(\w+)\s*-+>>?\+?\s*(\w+)\s*:\s*(.+)$", src))
        return items[:12]
    for m in re.finditer(r"\w+\s*(?:\[\[|\[\(|\(\(|\[|\(|\{)([^\]\)\}\[\(\{]{2,60})(?:\]\]|\)\]|\)\)|\]|\)|\})", src or ""):
        label = " ".join(m.group(1).split())
        if label.lower() not in seen:
            seen.add(label.lower())
            items.append({"title": label})
    return items[:12]


# ---- code --------------------------------------------------------------------------------------------------------

def uses_sdk(lang: str, code: str) -> bool:
    """Python that imports a package outside the standard library is a real-SDK sample (boto3, strands...): it cannot run in the sandbox and is shown as not run."""
    if lang != "python":
        return False
    std = sys.stdlib_module_names
    return any(m.group(1) not in std for m in re.finditer(r"(?m)^\s*(?:from|import)\s+([A-Za-z_]\w*)", code))


def denied(lang: str, code: str) -> str:
    rx = _PY_DENY if lang == "python" else _JS_DENY
    m = rx.search(code)
    return m.group(0).strip()[:40] if m else ""


class Assets:
    def __init__(self, llm: StudyLLM, store, *, runner: Runner | None = None, imager: Imager | None = None, root: Path | None = None, page_image: PageImage | None = None):
        self.llm, self.store, self.runner, self.imager, self.page_image = llm, store, runner, imager, page_image
        self.root = Path(root) if root else None

    def _engine(self, cid: str) -> str:
        try:
            return str(self.store.get_course(cid)["flags"].get("engine") or "auto")
        except Exception:  # noqa: BLE001 - a missing course just means the default engine
            return "auto"

    async def _repair(self, what: str, body: str, problem: str, cid: str, meter: Meter | None) -> str | None:
        prompt = prompts.render(prompts.load("study.repair"), what=what, problem=problem[:400], body=wrap_untrusted(what, body[:4000]))
        data, _ = await self.llm.ask_json("study_repair", prompt, lambda t: (d if isinstance(d := extract_json(t), dict) and str(d.get("text") or "").strip() else None),
                                          tiers=tiers_for(self._engine(cid), ("claude", "local")), tries=1, ref=cid, meter=meter)
        return str(data["text"]).strip() if data else None

    async def fix_diagram(self, block: dict, cid: str, meter: Meter | None) -> dict | None:
        ok, why = check_mermaid(block.get("mermaid", ""))
        if ok:
            return block
        body = block.get("mermaid", "")
        for _attempt in (1, 2):   # PR-06: two repairs before a diagram becomes a list
            fixed = await self._repair("Mermaid diagram", body, why, cid, meter)
            if not fixed:
                break
            ok2, why2 = check_mermaid(fixed)
            if ok2:
                return {**block, "mermaid": fixed}
            body, why = fixed, why2
        steps = steps_from_mermaid(block.get("mermaid", ""))
        return {"type": "steps", "items": steps} if len(steps) >= 2 else None

    async def check_code(self, block: dict, cid: str, meter: Meter | None) -> dict:
        lang = LANG.get(str(block.get("lang") or "").lower())
        code = block.get("text", "")
        if block.get("sdk") or uses_sdk(lang or "", code):
            return {**block, "sdk": True, "checked": "not_run"}      # real SDK or CLI usage taken from the docs: shown as it is, labelled "not run"
        if lang is None or self.runner is None or code.count("\n") + 1 > MAX_CODE_LINES or denied(lang, code):
            return {**block, "checked": "not_run"}
        res = await self._run(lang, code)
        if res.get("unavailable"):
            return {**block, "checked": "not_run"}        # no sandbox here: say "not run", do not spend a repair on a sample that may be fine
        if res["ok"]:
            return {**block, "checked": "ran", "output": res["stdout"][:MAX_OUTPUT].strip()}
        fixed = await self._repair("code sample", code, res["stderr"] or "it failed to run", cid, meter)
        if fixed and not denied(lang, fixed) and fixed.count("\n") + 1 <= MAX_CODE_LINES:
            res2 = await self._run(lang, fixed)
            if res2["ok"]:
                return {**block, "text": fixed, "checked": "ran", "output": res2["stdout"][:MAX_OUTPUT].strip()}
        return {**block, "checked": "failed"}

    async def _run(self, lang: str, code: str) -> dict:
        try:
            r = await self.runner(lang, code)
        except Exception as e:  # noqa: BLE001 - a missing or broken sandbox means "not verified", not a failed lesson
            log.info("study code run unavailable: %s", type(e).__name__)
            return {"ok": False, "unavailable": True, "stdout": "", "stderr": "the sample could not be run here"}
        return {"ok": bool(r.get("ok")), "stdout": str(r.get("stdout") or ""), "stderr": str(r.get("stderr") or "")[:500]}

    # ---- images ----------------------------------------------------------------------------------------------------
    def image_path(self, cid: str, aid: str) -> Path | None:
        return None if self.root is None else self.root / cid / f"{aid}.img"

    async def make_images(self, cid: str, lid: str, sections: list[dict], meter: Meter | None) -> bool:
        """Make the lesson's requested pictures; returns True when `sections` changed."""
        changed = False
        pending = [a for a in self._pending(cid, lid)]
        on = settings.get(self.store.st, "study.images") and self.imager is not None and self.root is not None
        sources = self.store.list_sources(cid)
        for a in pending:
            n = int(a["data"].get("from_source") or 0)
            borrowed = self.page_image is not None and self.root is not None and 1 <= n <= len(sources)
            credit = "Generated illustration"
            if borrowed:       # the source page's own picture, free, shown with credit to that site
                page = sources[n - 1]["url"]
                try:
                    data = await self.page_image(page)
                except Exception as e:  # noqa: BLE001 - no picture is fine
                    log.info("study source image failed: %s", type(e).__name__)
                    data = None
                host = (urlparse(page).hostname or "").removeprefix("www.")
                credit = f"Image from {host}" if host else "Image from a source page"
                if _image_kind(data) is None:
                    borrowed = False          # nothing usable there: fall back to making one when that is allowed
            if not borrowed:
                if not on or (meter is not None and meter.exhausted):
                    self._mark(a["id"], "skipped")
                    continue
                style = (self.store.get_course(cid)["flags"] or {}).get("image_style") or DEFAULT_STYLE
                try:
                    data = await self.imager(f"{a['data']['prompt']}. Style: {style}")
                except BudgetStop:
                    raise
                except (AppError, Exception) as e:  # noqa: BLE001 - no picture is fine: the lesson already teaches without it
                    log.info("study image failed: %s", type(e).__name__)
                    data = None
                if meter is not None:
                    meter.charge(settings.PRICE["image"])
                credit = "Generated illustration"
            kind = _image_kind(data)
            if not data or kind is None or len(data) > MAX_IMAGE_BYTES:
                self._mark(a["id"], "failed")
                continue
            path = self.image_path(cid, a["id"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            self.store.conn.execute("update study_asset set data=json_set(data,'$.mime',?,'$.bytes',?), status='ready' where id=?", (kind, len(data), a["id"]))
            self.store.conn.commit()
            block = {"type": "image", "src": f"/api/study/assets/{a['id']}", "alt": a["alt"] or "illustration", "credit": credit}
            if a["data"].get("caption"):
                block["caption"] = a["data"]["caption"]
            for s in sections:
                if s["id"] == a["data"].get("section"):
                    s["blocks"].insert(min(1, len(s["blocks"])), block)
                    changed = True
                    break
        return changed

    def _pending(self, cid: str, lid: str) -> list[dict]:
        import json  # noqa: PLC0415
        rows = self.store.conn.execute("select * from study_asset where course=? and lesson=? and kind='image' and status='pending' order by rowid", (cid, lid)).fetchall()
        return [{**dict(r), "data": json.loads(r["data"])} for r in rows]

    def _mark(self, aid: str, status: str):
        with self.store.conn:
            self.store.conn.execute("update study_asset set status=? where id=?", (status, aid))

    # ---- one lesson ------------------------------------------------------------------------------------------------
    async def process(self, cid: str, lid: str, meter: Meter | None = None) -> dict:
        """Check every diagram and code sample in a ready lesson and make its pictures; saves the lesson once if anything changed."""
        les = self.store.get_lesson(lid)
        sections, changed = les["sections"], False
        for s in sections:
            out = []
            for b in s["blocks"]:
                if b["type"] == "diagram":
                    nb = await self.fix_diagram(b, cid, meter)
                    changed |= nb != b
                    if nb is not None:
                        out.append(nb)
                    continue
                if b["type"] == "code":
                    nb = await self.check_code(b, cid, meter)
                    changed |= nb != b
                    out.append(nb)
                    continue
                out.append(b)
            s["blocks"] = out
        changed |= await self.make_images(cid, lid, sections, meter)
        if changed:
            self.store.set_lesson(lid, sections=sections)
        return self.store.get_lesson(lid)


def _image_kind(data: bytes | None) -> str | None:
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None
