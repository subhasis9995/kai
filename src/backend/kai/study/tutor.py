"""The tutor (PST-60..PST-65 / ST-9): chat that knows which lesson, section and selection the learner is on.

A question typed while a lesson is open is answered from a capped context pack (the current section in full, the rest of the lesson as outlines,
the course summary, the learner's weak spots) instead of the open web. The learner can also ask for a simpler rewrite, another example, a short quiz,
a term defined, or a deeper lesson: each is a normal action, logged in `study_event`, metered against the course, and saved so the reader can show it.
Intent is read with plain rules (no model call) so an in-lesson message never wanders into web search."""
import re
import time

from .. import prompts
from ..answer_view import validate_block
from ..errors import AppError, BudgetStop, Conflict
from ..taint import wrap_untrusted
from .lesson import _block_text
from .llm import Meter, StudyLLM, extract_json

PACK_CHARS, SECTION_CHARS, SELECTION_CHARS, FOCUS_TTL = 14000, 3500, 800, 20 * 60
_INTENTS = (
    ("quiz", re.compile(r"(?i)\b(quiz me|test me|test my|practice questions?|ask me (?:some )?questions?|give me (?:a )?quiz|questions on (?:this|it))\b")),
    ("simplify", re.compile(r"(?i)\b(simpler|simplify|simple words|plain (?:words|english)|eli5|like i'?m (?:5|five)|too (?:hard|difficult|complex|technical)|"
                            r"don'?t (?:get|understand)|did ?n'?t understand|confus\w+|lost me|easier)\b|সহজ|বুঝতে পারছি না")),
    ("example", re.compile(r"(?i)\b(another example|more examples?|an example|give (?:me )?(?:an )?example|show (?:me )?(?:an )?example|real[- ]world example|sample)\b|উদাহরণ")),
    ("deepen", re.compile(r"(?i)\b(add (?:a )?(?:deeper |new |extra )?lesson|deeper lesson|go deeper|advanced lesson|extend (?:this|the course)|teach me more about)\b")),
    ("define", re.compile(r"(?i)\b(define|what does .{1,40} mean|meaning of|glossary)\b")),
)
CAPABILITY = {"ask": "study_ask", "simplify": "study_simplify", "example": "study_example", "quiz": "study_quiz_me", "deepen": "study_add_lesson", "define": "study_define"}
_DEEPER = re.compile(r"(?i)\b(deeper|in depth|in detail|thoroughly|step by step|rigorous|prove|why exactly)\b")


def classify(text: str) -> str:
    """ask | simplify | example | quiz | deepen | define, from the words of the message."""
    for name, rx in _INTENTS:
        if rx.search(text or ""):
            return name
    return "ask"


def block_text(b: dict) -> str:
    t = b.get("type")
    if t == "code":
        return f"[code {b.get('lang', '')}]\n{b.get('text', '')}" + (f"\n[output]\n{b['output']}" if b.get("output") else "")
    if t == "table":
        return " | ".join(b.get("columns", [])) + "\n" + "\n".join(" | ".join(r) for r in b.get("rows", []))
    if t == "timeline":
        return "\n".join(f"{i.get('date', '')}: {i.get('title', '')} {i.get('detail', '')}" for i in b.get("items", []))
    if t == "diagram":
        return f"[diagram: {b.get('alt') or 'flow'}]\n{b.get('mermaid', '')[:600]}"
    if t == "list":
        return "\n".join(f"- {i.get('title', '')}" for i in b.get("items", []))
    if t == "math":
        return b.get("tex", "")
    return _block_text(b)


def section_text(s: dict, limit: int = SECTION_CHARS) -> str:
    return "\n".join(t for t in (block_text(b) for b in s["blocks"]) if t.strip())[:limit]


def _outline(s: dict) -> str:
    kp = next((b for b in s["blocks"] if b["type"] == "keypoints"), None)
    if kp:
        return "; ".join(i["text"] for i in kp["items"])[:240]
    first = next((t for t in (block_text(b) for b in s["blocks"]) if t.strip()), "")
    return first[:200]


class Focus:
    """What the reader has open, per chat session. Cleared when the reader closes; expires on its own."""

    def __init__(self, clock=time.monotonic):
        self._f: dict[str, dict] = {}
        self.clock = clock

    def set(self, session: str, course: str, lesson: str | None = None, section: str | None = None, selection: str = "") -> dict:
        self._f[session] = {"course": course, "lesson": lesson, "section": section, "selection": (selection or "")[:SELECTION_CHARS], "at": self.clock()}
        return self._f[session]

    def get(self, session: str | None) -> dict | None:
        f = self._f.get(session or "")
        if f is None:
            return None
        if self.clock() - f["at"] > FOCUS_TTL:
            self._f.pop(session, None)
            return None
        return f

    def clear(self, session: str) -> None:
        self._f.pop(session, None)


class Tutor:
    def __init__(self, llm: StudyLLM, store, practice, courses=None):
        self.llm, self.store, self.practice, self.courses = llm, store, practice, courses

    # ---- context ---------------------------------------------------------------------------------------------------
    def pack(self, cid: str, lid: str | None = None, section: str | None = None, selection: str = "", history: str = "") -> str:
        course = self.store.get_course(cid)
        parts = [f"COURSE: {(course['outline'] or {}).get('title') or course['subject']} ({course['mode']}, {course['level']})", f"SUMMARY: {course['summary']}"]
        if course["objectives"]:
            parts.append("OBJECTIVES: " + "; ".join(course["objectives"]))
        lessons = self.store.list_lessons(cid, with_sections=False)
        parts.append("LESSONS: " + "; ".join(f"{i}. {x['title']}" for i, x in enumerate(lessons, 1)))
        if lid:
            les = self.store.get_lesson(lid)
            n = next((i for i, x in enumerate(lessons, 1) if x["id"] == lid), 0)
            parts.append(f"CURRENT LESSON {n}: {les['title']} (goal: {les['goal']})")
            cur = next((s for s in les["sections"] if s["id"] == section), None) if section else None
            if cur is not None:
                parts.append(f"CURRENT SECTION [{cur['id']}] {cur['title']}:\n{section_text(cur)}")
            parts.extend(f"SECTION [{s['id']}] {s['title']}: {_outline(s)}" for s in les["sections"] if cur is None or s["id"] != cur["id"])
        if selection.strip():
            parts.append("THE LEARNER SELECTED THIS TEXT:\n" + selection.strip()[:SELECTION_CHARS])
        weak = self.practice.weak_lessons(cid, 3)
        if weak:
            parts.append("WEAK SPOTS: " + "; ".join(f"{w['title']} ({int(w['mastery'] * 100)}%)" for w in weak))
        if history.strip():
            parts.append("RECENT CHAT:\n" + history.strip()[-1500:])
        return "\n\n".join(parts)[:PACK_CHARS]

    def _meter(self, cid: str) -> Meter:
        return Meter(cap=0.0, on_charge=lambda usd: self.store.add_cost(cid, usd))

    def _where(self, cid: str, lid: str | None, section: str | None) -> str:
        if not lid:
            return ""
        lessons = self.store.list_lessons(cid, with_sections=False)
        n = next((i for i, x in enumerate(lessons, 1) if x["id"] == lid), 0)
        les = self.store.get_lesson(lid)
        sec = next((s["title"] for s in les["sections"] if s["id"] == section), "")
        return f"lesson {n}" + (f" · {sec}" if sec else "")

    def _actions(self, focus: str, in_course: bool, section: bool) -> list[dict]:
        acts = []
        if section:
            acts += [{"label": "Explain simpler", "send": "Explain this part simpler"}, {"label": "Another example", "send": "Give me another example of this"}]
        acts.append({"label": "Quiz me on this", "send": "Quiz me on this lesson"})
        if not in_course and focus:
            acts.append({"label": f"Add a lesson on {focus}"[:60], "send": f"Add a lesson about {focus}"})
        elif focus:
            acts.append({"label": "Go deeper", "send": f"Add a deeper lesson about {focus}"})
        return acts[:4]

    # ---- the one entry point ---------------------------------------------------------------------------------------
    async def respond(self, text: str, f: dict, history: str = "") -> tuple[str, dict]:
        """-> (reply text, message meta). Never raises for a model problem: the reply says what could not be done."""
        cid, lid, section = f["course"], f.get("lesson"), f.get("section")
        intent = classify(text)
        try:
            self.store.get_course(cid)
            if intent == "simplify" and lid and section:
                return await self.variant(cid, lid, section, "simple")
            if intent == "example" and lid and section:
                return await self.variant(cid, lid, section, "example")
            if intent == "quiz" and lid:
                return await self.quiz_me(cid, lid)
            if intent == "deepen":
                return await self.deepen(cid, lid, text)
            if intent == "define":
                return await self.define(cid, lid, text)
            return await self.ask(cid, text, lid=lid, section=section, selection=f.get("selection", ""), history=history)
        except BudgetStop:
            return "This course has reached its spending limit, so I can't use the model for it right now. Raise the study budget in Settings and ask again.", {"study_ref": cid}
        except AppError as e:
            return f"I couldn't do that: {e.message} {getattr(e, 'hint', '') or ''}".strip(), {"study_ref": cid}

    async def ask(self, cid: str, question: str, *, lid: str | None = None, section: str | None = None, selection: str = "", history: str = "") -> tuple[str, dict]:
        course = self.store.get_course(cid)
        prompt = prompts.render(prompts.load("study.ask"), lang="Bengali (keep code and technical names in English)" if course["lang"] == "bn" else "English",
                                pack=wrap_untrusted("course_material", self.pack(cid, lid, section, selection, history)), question=question[:1500])
        meter = self._meter(cid)
        tiers = ("claude", "local") if _DEEPER.search(question) else ("local", "claude")
        data, tier = None, None
        for tier in tiers:
            data, tier = await self.llm.ask_json("study_ask", prompt, _parse_answer, tiers=(tier,), tries=1, ref=cid, meter=meter)
            if data is not None and (data["confidence"] >= 0.5 or tier == "claude"):
                break
        if data is None:
            return "I couldn't work out an answer just now. Try asking again, or open the lesson and re-read that section.", {"study_ref": cid, "study_lesson": lid}
        sec = ""
        if lid:
            hit = next((x for x in self.store.get_lesson(lid)["sections"] if x["id"] == (data["section"] or section)), None)
            if hit is not None:
                sec = f"(see {self._where(cid, lid, hit['id'])})"
        self.store.add_event(cid, lid, "ask", question[:500])
        answer = data["answer"].rstrip() + (f"\n\n*{sec.strip()}*" if sec else "")
        if not data["in_course"]:
            answer += "\n\n*This goes beyond what the course covers.*"
        return answer, {"study_ref": cid, "study_lesson": lid, "study_actions": self._actions(data["focus"], data["in_course"], bool(section)), "study_tier": tier}

    # ---- variants --------------------------------------------------------------------------------------------------
    async def variant(self, cid: str, lid: str, section_id: str, kind: str) -> tuple[str, dict]:
        course, les = self.store.get_course(cid), self.store.get_lesson(lid)
        sec = next((s for s in les["sections"] if s["id"] == section_id), None)
        if sec is None:
            raise Conflict("That section is not in this lesson.")
        task = ("Rewrite it in simpler words: shorter sentences, everyday analogy, no jargon without a definition, same facts."
                if kind == "simple" else "Write one more concrete example of the same idea, different from the one given, small enough to follow in a minute.")
        prompt = prompts.render(prompts.load("study.variant"), level=course["level"], lang="Bengali (keep code and technical names in English)" if course["lang"] == "bn" else "English",
                                task=task, lesson=les["title"], title=sec["title"], section=wrap_untrusted("section", section_text(sec)))
        data, _ = await self.llm.ask_json("study_variant", prompt, _parse_blocks, tiers=("local", "claude"), ref=cid, meter=self._meter(cid))
        if data is None:
            return "I couldn't rewrite that just now. Try again in a moment.", {"study_ref": cid, "study_lesson": lid}
        variants = dict(les["variants"])
        variants.setdefault(section_id, {})[kind] = data
        self.store.set_lesson(lid, variants=variants)
        self.store.add_event(cid, lid, "simplify" if kind == "simple" else "example", sec["title"])
        text = "\n\n".join(t for t in (block_text(b) for b in data) if t.strip())
        head = "Here is that part in simpler words:" if kind == "simple" else "Here is another example:"
        return f"{head}\n\n{text}\n\n*It is saved on the lesson page too.*", {"study_ref": cid, "study_lesson": lid, "study_variant": {"section": section_id, "kind": kind},
                                                                          "study_actions": self._actions("", True, True)[:3]}

    # ---- quiz, define, deepen --------------------------------------------------------------------------------------
    async def quiz_me(self, cid: str, lid: str) -> tuple[str, dict]:
        n = await self.practice.quiz_lesson(cid, lid, 3, meter=self._meter(cid))
        les = self.store.get_lesson(lid)
        self.store.add_event(cid, lid, "quiz", les["title"])
        if not n:
            return "I couldn't make questions for this lesson just now. Try again in a moment.", {"study_ref": cid, "study_lesson": lid}
        return (f"I made {n} questions on **{les['title']}**. Open the quiz to answer them; you'll see an explanation for each.",
                {"study_ref": cid, "study_lesson": lid, "study_open": f"/study/{cid}/quiz?lesson={lid}"})

    async def define(self, cid: str, lid: str | None, text: str) -> tuple[str, dict]:
        m = re.search(r"(?i)(?:define|what does|meaning of|glossary)\s+[\"“']?(.{1,60}?)[\"”']?(?:\s+mean)?\s*[?.!]*$", text.strip())
        term = (m.group(1) if m else "").strip()
        if not term:
            return await self.ask(cid, text, lid=lid)
        reply, meta = await self.ask(cid, f"Define '{term}' in one or two plain sentences, as used in this course.", lid=lid)
        course = self.store.get_course(cid)
        flags = dict(course["flags"])
        flags.setdefault("glossary", {})[term[:60]] = re.sub(r"\n\n\*.*", "", reply)[:400]
        self.store.update_course(cid, flags=flags)
        self.store.add_event(cid, lid, "define", term)
        return reply, meta

    async def deepen(self, cid: str, lid: str | None, text: str) -> tuple[str, dict]:
        if self.courses is None:
            return "Adding lessons isn't available right now.", {"study_ref": cid}
        course = self.store.get_course(cid)
        asked = re.sub(r"(?i)^\s*(?:please\s+)?(?:add|make|write)\s+(?:me\s+)?(?:a\s+|another\s+)?(?:deeper\s+|new\s+|extra\s+|advanced\s+)?lesson\s*(?:about|on|for|covering)?\s*", "", text).strip(" .!?")
        here = self.store.get_lesson(lid) if lid else None
        topic = asked if asked and asked.lower() != text.strip(" .!?").lower() else (here["title"] if here else course["subject"])
        mods = self.store.list_modules(cid)
        module = (here["module"] if here else None) or (mods[-1]["id"] if mods else None)
        if module is None:
            return "This course has no modules yet, so there is nowhere to add a lesson.", {"study_ref": cid}
        title = (topic[:1].upper() + topic[1:])[:120] if asked and asked.lower() != text.strip(" .!?").lower() else f"Deeper: {topic}"[:120]
        new = await self.courses.add_lesson(cid, module, title, f"go deeper on {topic}", focus_lesson=lid)
        self.store.add_event(cid, lid, "add_lesson", topic)
        return (f"I'm adding a lesson called **{new['title']}** to this course. It appears in the lesson list as soon as it's written.",
                {"study_ref": cid, "study_lesson": new["id"], "study_open": f"/study/{cid}?lesson={new['id']}"})


def _parse_answer(text: str) -> dict | None:
    d = extract_json(text)
    if not isinstance(d, dict) or not str(d.get("answer") or "").strip():
        return None
    try:
        conf = max(0.0, min(1.0, float(d.get("confidence", 0.7))))
    except (TypeError, ValueError):
        conf = 0.7
    return {"answer": str(d["answer"]).strip()[:4000], "section": str(d.get("section") or "")[:60], "in_course": bool(d.get("in_course", True)),
            "confidence": conf, "focus": " ".join(str(d.get("focus") or "").split())[:60]}


def _parse_blocks(text: str) -> list[dict] | None:
    d = extract_json(text)
    raw = d.get("blocks") if isinstance(d, dict) else None
    if not isinstance(raw, list):
        return None
    out = [b for b in (validate_block(x) for x in raw[:4]) if b and b["type"] in ("markdown", "callout", "keypoints", "steps", "code", "table")]
    return out or None
