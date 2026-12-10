"""Lesson stage (PST-14, PST-45 / ST-4): write one lesson as sections of typed blocks, validate it, repair once, save it.

A lesson is `{"sections": [{"id", "title", "blocks": [...]}]}`; blocks come from the answer-view catalog (so they render with the chat's own
renderer) and are repaired or dropped by `answer_view.validate_block`. Citations are `[n]` markers and `cite` lists: any number that is not a
source this lesson was given is removed, so a source chip always names a page that was really read. Hard problems (too few sections, no
content) fail the lesson; soft ones (no recap, no exercise, long prose) cause one repair attempt and are otherwise accepted and recorded."""
import datetime
import re

from .. import prompts
from ..answer_view import validate_block
from ..errors import AppError, BudgetStop
from ..taint import wrap_untrusted
from .llm import Meter, StudyLLM, extract_json, tiers_for
from .research import demojibake

MIN_SECTIONS, MAX_SECTIONS, MAX_BLOCKS_PER_SECTION, MAX_PROSE_WORDS = 4, 10, 7, 460   # PR-05: 170-word sections made thin pages
TEMPLATES = {
    "technical": "Sections in this order: why it matters and where it fits; the core idea, with exact names of the components involved; "
                 "architecture (an architecture diagram: a Mermaid flowchart with one subgraph per layer or trust boundary and every real component as a node, then a table of components: name, role, notes); "
                 "how a request flows (a Mermaid sequenceDiagram with the real participants, then a steps block explaining each message); "
                 "a worked example (real SDK or CLI code from the notes, then a steps block that explains it line by line); limits, quotas, pricing and trade-offs (a table); "
                 "common mistakes; try it (an exercise); recap.",
    "general": "Sections in this order: a short story or hook; the key ideas; how it fits together (a diagram, table or timeline); a concrete case or example; common misconceptions; reflect (an exercise); recap.",
    "exam": "Sections in this order: the must-know summary; a worked example; definitions or formulas (a table); common traps; practice questions (exercises); recap.",
}
READING = {"beginner": "plain words, short sentences, no jargon without a definition", "intermediate": "clear and direct; assume the basics, define anything new", "advanced": "precise and concise; assume strong fundamentals, explain trade-offs and internals"}
_CITE = re.compile(r"\[(\d{1,3})\]")
_HARD_TYPES = {"markdown", "callout", "keypoints", "steps", "code", "diagram", "table", "timeline", "math", "exercise", "quote", "list", "checklist", "compare", "stats"}


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text or ""))


def fix_cites(text: str, allowed: set[int]) -> str:
    """Remove `[n]` markers that name a source the lesson was not given."""
    return _CITE.sub(lambda m: m.group(0) if int(m.group(1)) in allowed else "", text)


def _clean_cite(block: dict, allowed: set[int]) -> dict:
    t = block.get("type")
    if t in ("markdown", "callout", "quote"):
        block["text"] = fix_cites(block.get("text", ""), allowed).strip()
    if t in ("keypoints", "list", "timeline") and isinstance(block.get("items"), list):
        for it in block["items"]:
            if isinstance(it, dict) and it.get("cite"):
                it["cite"] = [n for n in it["cite"] if n in allowed]
                if not it["cite"]:
                    it.pop("cite")
            if isinstance(it, dict):
                for k in ("text", "title", "detail"):
                    if isinstance(it.get(k), str):
                        it[k] = fix_cites(it[k], allowed)
    if t == "steps" and isinstance(block.get("items"), list):
        for it in block["items"]:
            for k in ("title", "detail"):
                if isinstance(it.get(k), str):
                    it[k] = fix_cites(it[k], allowed)
    return block


def _block_text(b: dict) -> str:
    t = b.get("type")
    if t in ("markdown", "callout", "quote"):
        return b.get("text", "")
    if t == "keypoints":
        return " ".join(i.get("text", "") for i in b.get("items", []))
    if t == "steps":
        return " ".join(f"{i.get('title', '')} {i.get('detail', '')}" for i in b.get("items", []))
    if t == "exercise":
        return f"{b.get('prompt', '')} {b.get('hint', '')} {b.get('solution', '')}"
    return ""


def _section_id(title: str, used: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:30] or "section"
    sid, n = base, 2
    while sid in used:
        sid, n = f"{base}-{n}", n + 1
    used.add(sid)
    return sid


SENTENCE_LIMIT = {"beginner": 22, "intermediate": 30}


def avg_sentence_words(sections: list[dict]) -> float:
    """Average words per sentence over the explanation text of a lesson (markdown and callouts)."""
    text = " ".join(b.get("text", "") for s in sections for b in s["blocks"] if b["type"] in ("markdown", "callout"))
    text = re.sub(r"`[^`]*`", " code ", text)
    sentences = [x for x in re.split(r"(?<=[.!?])\s+|\n+", text) if _words(x) >= 3]
    return sum(_words(x) for x in sentences) / len(sentences) if sentences else 0.0


def validate_lesson(data, mode: str, allowed: set[int], level: str = "") -> tuple[dict | None, list[str], list[str]]:
    """-> (lesson or None, hard problems, soft problems). `lesson` has `sections` and `image_requests` (pictures to make later)."""
    hard, soft = [], []
    raw = data.get("sections") if isinstance(data, dict) else data if isinstance(data, list) else None
    if not isinstance(raw, list):
        return None, ["The reply has no sections list."], []
    sections, used, images = [], set(), []
    for s in raw[:MAX_SECTIONS + 3]:
        if not isinstance(s, dict):
            continue
        title = " ".join(str(s.get("title") or "").split())[:120]
        if not title or not isinstance(s.get("blocks"), list):
            continue
        sid = _section_id(title, used)
        blocks = []
        for b in s["blocks"]:
            if isinstance(b, dict) and b.get("type") == "image" and not b.get("src"):
                if str(b.get("prompt") or "").strip() and len(images) < 1:
                    src_n = b.get("from_source") if isinstance(b.get("from_source"), int) and not isinstance(b.get("from_source"), bool) and b.get("from_source") in allowed else 0
                    images.append({"section": sid, "prompt": str(b["prompt"]).strip()[:500], "from_source": src_n, "alt": " ".join(str(b.get("alt") or "").split())[:200] or title,
                                   "caption": " ".join(str(b.get("caption") or "").split())[:300]})
                continue
            if isinstance(b, dict) and b.get("type") == "prose":      # models like this shape; markdown is the catalog's plain explanation block
                b = {"type": "markdown", "text": b.get("text") or "\n\n".join(str(x.get("text", "")) for x in b.get("sections", []) if isinstance(x, dict))}
            fixed = validate_block(b) if isinstance(b, dict) else None
            if fixed is None or fixed["type"] not in _HARD_TYPES:
                continue
            fixed = _clean_cite(fixed, allowed)
            for k in ("text", "caption", "alt"):
                if isinstance(fixed.get(k), str):
                    fixed[k] = demojibake(fixed[k])
            if fixed["type"] in ("markdown", "callout") and not fixed.get("text"):
                continue
            blocks.append(fixed)
            if len(blocks) >= MAX_BLOCKS_PER_SECTION:
                break
        if blocks:
            sections.append({"id": sid, "title": title, "blocks": blocks})
    sections = sections[:MAX_SECTIONS]
    if len(sections) < MIN_SECTIONS:
        hard.append(f"Only {len(sections)} usable sections: write {MIN_SECTIONS} to {MAX_SECTIONS}.")
        return None, hard, soft
    kinds = {b["type"] for s in sections for b in s["blocks"]}
    if "exercise" not in kinds:
        soft.append("Add an exercise block.")
    if "keypoints" not in {b["type"] for b in sections[-1]["blocks"]}:
        soft.append("Finish with a Recap section that has a keypoints block.")
    if mode == "technical":
        kinds_of_diagram = diagram_kinds(sections)
        if "architecture" not in kinds_of_diagram:
            soft.append("Add an architecture diagram: a Mermaid flowchart (graph TB/LR) with subgraphs for layers or boundaries and the real components as nodes.")
        if "sequence" not in kinds_of_diagram:
            soft.append("Add a Mermaid sequenceDiagram that shows how one real request flows between the real components.")
        if not ({"code", "steps"} & kinds):
            soft.append("Add a worked example: code, CLI or config, then a steps block that explains it.")
    limit = SENTENCE_LIMIT.get(level)
    if limit and (avg := avg_sentence_words(sections)) > limit:
        soft.append(f"Sentences average {avg:.0f} words: for a {level} learner keep them under {limit} by splitting long ones.")
    for s in sections:
        w = sum(_words(_block_text(b)) for b in s["blocks"] if b["type"] in ("markdown", "callout"))
        if w > MAX_PROSE_WORDS:
            soft.append(f"Section '{s['title']}' has {w} words of prose: keep it under {MAX_PROSE_WORDS - 40}.")
    return {"sections": sections, "image_requests": images}, hard, soft


def diagram_kinds(sections: list[dict]) -> set[str]:
    """`architecture` (a flowchart/graph with at least one subgraph or 5+ nodes, or an architecture-beta/C4/block diagram) and/or `sequence`."""
    out = set()
    for s in sections:
        for b in s["blocks"]:
            if b.get("type") != "diagram":
                continue
            m = str(b.get("mermaid") or "").lstrip()
            head = m.split("\n", 1)[0].strip().lower()
            if head.startswith("sequencediagram"):
                out.add("sequence")
            elif head.startswith(("architecture-beta", "c4", "block-beta")):
                out.add("architecture")
            elif head.startswith(("flowchart", "graph")) and ("subgraph" in m.lower() or len(set(re.findall(r"^\s*([A-Za-z][\w]*)\s*[\[(\{>]", m, re.M))) >= 5):
                out.add("architecture")
    return out


def lesson_words(lesson: dict) -> int:
    return sum(_words(_block_text(b)) for s in lesson["sections"] for b in s["blocks"])


def recap_of(lesson: dict | None) -> str:
    """What an earlier lesson ended with, one line per key point (for 'do not repeat this')."""
    if not lesson or not lesson.get("sections"):
        return "nothing yet: this is the first lesson"
    for b in reversed(lesson["sections"][-1]["blocks"]):
        if b["type"] == "keypoints":
            return "; ".join(i["text"] for i in b["items"])[:600]
    return lesson["title"]


def duplicate_overlap(lesson: dict, earlier: list[dict]) -> float:
    """Share (0..1) of this lesson's markdown paragraphs that already appear in earlier lessons (PST-45)."""
    def paras(les):
        return {re.sub(r"\W+", " ", p.lower()).strip() for s in les["sections"] for b in s["blocks"] if b["type"] == "markdown" for p in b["text"].split("\n\n") if len(p) > 60}
    mine = paras(lesson)
    if not mine:
        return 0.0
    seen = set().union(*(paras(e) for e in earlier)) if earlier else set()
    return len(mine & seen) / len(mine)


def _module_notes(store, cid: str, lesson: dict) -> set:
    """Ids of the notes tied to this lesson's module or to no module (real code snippets the curriculum did not hand to any one lesson)."""
    return {n["id"] for n in store.list_notes(cid) if n.get("module") in (None, lesson["module"])}


class LessonWriter:
    def __init__(self, llm: StudyLLM, store):
        self.llm, self.store = llm, store

    def _inputs(self, cid: str, lesson: dict):
        sources = self.store.list_sources(cid)
        number = {s["id"]: i for i, s in enumerate(sources, 1)}
        by_id = {n["id"]: n for n in self.store.list_notes(cid)}
        notes = [by_id[i] for i in lesson["note_ids"] if i in by_id]
        if not notes and not lesson["general"]:
            notes = self.store.list_notes(cid, module=lesson["module"])[:12]
        if not notes:   # PR-05: rather than "general knowledge", lean on the course notes closest to this lesson
            words = {w for w in re.findall(r"[a-z0-9]{4,}", f"{lesson['title']} {lesson['goal']}".lower())}
            scored = sorted(by_id.values(), key=lambda n: -len(words & set(re.findall(r"[a-z0-9]{4,}", n["text"].lower()))))
            notes = [n for n in scored[:14] if words & set(re.findall(r"[a-z0-9]{4,}", n["text"].lower()))]
        have = {n["id"] for n in notes}
        notes += [n for n in self.store.list_notes(cid) if n["kind"] == "code" and n["id"] not in have and n["id"] in _module_notes(self.store, cid, lesson)][:3 if notes else 0]
        allowed = {number[n["source"]] for n in notes if n.get("source") in number}
        listing = "\n".join(f"[{number.get(n['source'], 0)}] ({n['kind']}) {n['text']}" for n in notes if n.get("source") in number) or "(no notes: write from general knowledge, with no citations)"
        return notes, allowed, listing

    async def write(self, cid: str, lid: str, *, meter: Meter | None = None) -> dict:
        """Write, validate, repair once, save. Returns the saved lesson row. A lesson that cannot be written is saved as `failed` with a plain reason."""
        course, lesson = self.store.get_course(cid), self.store.get_lesson(lid)
        module = next((m for m in self.store.list_modules(cid) if m["id"] == lesson["module"]), {"title": ""})
        ordered = self.store.list_lessons(cid)
        pos = next((i for i, x in enumerate(ordered) if x["id"] == lid), 0)
        prev = next((x for x in reversed(ordered[:pos]) if x["status"] == "ready"), None)
        _notes, allowed, listing = self._inputs(cid, lesson)
        from .entity import Entity  # noqa: PLC0415
        focus = Entity.from_dict((course.get("flags") or {}).get("entity"), course["subject"]).focus()
        self.store.set_lesson(lid, status="writing", error=None)
        problems = ""
        best, best_problems, last_err = None, None, ""
        engine = str(course["flags"].get("engine") or "auto")
        for tier in tiers_for(engine, ("claude", "local")):
            for attempt in (1, 2):
                prompt = prompts.render(prompts.load("study.lesson"), level=course["level"], lang="Bengali (keep code and technical names in English)" if course["lang"] == "bn" else "English",
                                        course=(course["outline"] or {}).get("title") or course["subject"], module=module["title"], number=pos + 1, title=lesson["title"], goal=lesson["goal"],
                                        mode=course["mode"], outline=TEMPLATES.get(course["mode"], TEMPLATES["general"]), reading=READING.get(course["level"], READING["beginner"]),
                                        allowed=", ".join(f"[{n}]" for n in sorted(allowed)) or "none: do not cite", recap=recap_of(prev), problems=problems, today=datetime.date.today().isoformat(),
                                        notes=wrap_untrusted("research_notes", listing), focus=focus)
                try:
                    reply = await self.llm.ask("study_lesson", prompt, tier=tier, ref=cid, meter=meter)
                except BudgetStop:
                    self.store.set_lesson(lid, status="todo")
                    raise
                except AppError as e:
                    last_err = e.message
                    break
                les, hard, soft = validate_lesson(extract_json(reply.text), course["mode"], allowed, course["level"])
                if les is not None and (overlap := duplicate_overlap(les, [x for x in ordered if x["status"] == "ready" and x["id"] != lid])) > 0.5:
                    soft.append(f"{int(overlap * 100)}% of the paragraphs repeat earlier lessons: say new things and refer back instead of repeating.")
                score = (len(hard), len(soft))
                if les is not None and (best is None or score < best_problems):
                    best, best_problems = les, score
                if les is not None and not soft:
                    break
                problems = "Your last answer had these problems, fix them:\n- " + "\n- ".join(hard + soft) + "\n"
                if attempt == 2:
                    break
            if best is not None:
                break
            problems = ""
        if best is None:
            self.store.set_lesson(lid, status="failed", error=(last_err or "The model did not return a usable lesson.")[:300])
            return self.store.get_lesson(lid)
        for req in best["image_requests"]:
            self.store.add_asset(cid, lid, "image", {"prompt": req["prompt"], "section": req["section"], "caption": req["caption"], "from_source": req.get("from_source", 0)}, alt=req["alt"], status="pending")
        words = lesson_words(best)
        self.store.set_lesson(lid, status="ready", sections=best["sections"], words=words, time_min=max(lesson["time_min"] or 0, round(words / 180) + 2), error=None)
        return self.store.get_lesson(lid)
