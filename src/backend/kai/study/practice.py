"""Practice (PST-50, PST-51, PST-54 / ST-3.6, ST-9): module quizzes and flashcards from the lesson text only, spaced repetition, mastery.

Questions and cards are generated per module from that module's own lessons and linked to a lesson id, so a wrong answer points back to what
to re-read. A question is kept only when it has one right option, distinct options, an explanation, a real lesson, and a stem that does not
give the answer away."""
import datetime
import re

from .. import prompts
from ..errors import Conflict, NotFound
from ..taint import wrap_untrusted
from .lesson import _block_text
from .llm import Meter, StudyLLM, extract_json, tiers_for

MAX_LESSON_CHARS, MAX_Q, MAX_CARDS = 1800, 8, 14
GRADES = {"again": 0, "hard": 1, "good": 2, "easy": 3}


def lesson_text(les: dict) -> str:
    parts = []
    for s in les["sections"]:
        body = " ".join(t for t in (_block_text(b) for b in s["blocks"]) if t)
        if body:
            parts.append(f"{s['title']}: {body}")
    return " ".join(parts)[:MAX_LESSON_CHARS]


def _norm(t: str) -> str:
    return re.sub(r"\W+", " ", str(t).lower()).strip()


def validate_practice(data, n_lessons: int) -> dict | None:
    """-> {"questions": [...], "cards": [...]} with `lesson` as a 0-based index, or None when there is nothing usable."""
    if not isinstance(data, dict):
        return None
    qs, seen_q = [], set()
    for q in data.get("questions") or []:
        if not isinstance(q, dict):
            continue
        opts = [" ".join(str(o).split())[:200] for o in q.get("options") or [] if str(o).strip()] if isinstance(q.get("options"), list) else []
        try:
            ans, les = int(q.get("answer")), int(q.get("lesson")) - 1
        except (TypeError, ValueError):
            continue
        text, why = " ".join(str(q.get("question") or "").split())[:400], " ".join(str(q.get("why") or "").split())[:500]
        if not (3 <= len(opts) <= 5) or len({_norm(o) for o in opts}) != len(opts) or not 0 <= ans < len(opts) or not 0 <= les < n_lessons:
            continue
        right = _norm(opts[ans])
        if len(text) < 8 or len(why) < 10 or _norm(text) in seen_q or (len(right) >= 5 and right in _norm(text)):
            continue
        seen_q.add(_norm(text))
        qs.append({"lesson": les, "question": text, "options": opts, "answer": ans, "why": why})
    cards, seen_c = [], set()
    for c in data.get("cards") or []:
        if not isinstance(c, dict):
            continue
        front, back = " ".join(str(c.get("front") or "").split())[:200], " ".join(str(c.get("back") or "").split())[:400]
        try:
            les = int(c.get("lesson")) - 1
        except (TypeError, ValueError):
            les = -1
        if len(front) < 3 or len(back) < 2 or _norm(front) in seen_c or not 0 <= les < n_lessons:
            continue
        seen_c.add(_norm(front))
        cards.append({"lesson": les, "front": front, "back": back})
    qs, cards = qs[:MAX_Q], cards[:MAX_CARDS]
    return {"questions": qs, "cards": cards} if qs or cards else None


def grade_card(card: dict, grade: str, now: datetime.datetime | None = None) -> dict:
    """SM-2 style update -> the card fields to store: ease, interval_days, due, reps, lapses."""
    if grade not in GRADES:
        raise ValueError(f"unknown grade {grade!r}")
    now = now or datetime.datetime.now(datetime.UTC)
    ease, interval, reps, lapses = float(card["ease"]), float(card["interval_days"]), int(card["reps"]), int(card["lapses"])
    if grade == "again":
        ease, reps, lapses, interval = max(1.3, ease - 0.2), 0, lapses + 1, 0.0
        due = now + datetime.timedelta(minutes=10)
    else:
        if grade == "hard":
            interval, ease = max(1.0, round(interval * 1.2)), max(1.3, ease - 0.15)
        elif reps == 0:
            interval = 1.0 if grade == "good" else 3.0
        elif reps == 1:
            interval = 3.0 if grade == "good" else 5.0
        else:
            interval = float(round(interval * ease * (1.3 if grade == "easy" else 1.0)))
        if grade == "easy":
            ease += 0.15
        reps += 1
        due = now + datetime.timedelta(days=interval)
    return {"ease": round(ease, 2), "interval_days": interval, "due": due.isoformat(), "reps": reps, "lapses": lapses}


class Practice:
    def __init__(self, llm: StudyLLM, store):
        self.llm, self.store = llm, store

    async def make(self, cid: str, mid: str, meter: Meter | None = None) -> dict:
        """Quiz questions and flashcards for one module (replaces any earlier ones for it)."""
        course = self.store.get_course(cid)
        lessons = [x for x in self.store.list_lessons(cid, module=mid) if x["status"] == "ready"]
        if not lessons:
            return {"questions": 0, "cards": 0}
        listing = "\n\n".join(f"Lesson {i}: {x['title']}\n{lesson_text(x)}" for i, x in enumerate(lessons, 1))
        prompt = prompts.render(prompts.load("study.quiz"), subject=course["subject"], level=course["level"], lang="Bengali (keep code and technical names in English)" if course["lang"] == "bn" else "English",
                                lessons=wrap_untrusted("lesson_text", listing))
        data, _ = await self.llm.ask_json("study_quiz", prompt, lambda t: validate_practice(extract_json(t), len(lessons)), tiers=tiers_for(str(course["flags"].get("engine") or "auto"), ("local", "claude")), ref=cid, meter=meter)
        if data is None:
            return {"questions": 0, "cards": 0}
        with self.store.conn:
            self.store.conn.execute("delete from study_quiz where course=? and module=?", (cid, mid))
            self.store.conn.execute("delete from study_card where course=? and lesson in (select id from study_lesson where module=?)", (cid, mid))
        for q in data["questions"]:
            self.store.add_quiz(cid, mid, lessons[q["lesson"]]["id"], {k: q[k] for k in ("question", "options", "answer", "why")})
        for c in data["cards"]:
            self.store.add_card(cid, lessons[c["lesson"]]["id"], c["front"], c["back"])
        return {"questions": len(data["questions"]), "cards": len(data["cards"])}

    async def quiz_lesson(self, cid: str, lid: str, n: int = 3, meter: Meter | None = None) -> int:
        """A short quiz on ONE lesson, added to the course's questions (nothing is replaced). Returns how many questions were kept."""
        course, les = self.store.get_course(cid), self.store.get_lesson(lid)
        if les["status"] != "ready":
            return 0
        prompt = prompts.render(prompts.load("study.quiz"), subject=course["subject"], level=course["level"], lang="Bengali (keep code and technical names in English)" if course["lang"] == "bn" else "English",
                                lessons=wrap_untrusted("lesson_text", f"Lesson 1: {les['title']}\n{lesson_text(les)}"))
        data, _ = await self.llm.ask_json("study_quiz", prompt, lambda t: validate_practice(extract_json(t), 1), tiers=tiers_for(str(course["flags"].get("engine") or "auto"), ("local", "claude")), ref=cid, meter=meter)
        if data is None or not data["questions"]:
            return 0
        fresh = [q for q in data["questions"] if _norm(q["question"]) not in {_norm(x["q"]["question"]) for x in self.store.list_quiz(cid, lesson=lid)}][:n]
        for q in fresh:
            self.store.add_quiz(cid, les["module"], lid, {k: q[k] for k in ("question", "options", "answer", "why")})
        return len(fresh)

    # ---- quiz ------------------------------------------------------------------------------------------------------
    def quiz(self, cid: str, mid: str | None = None, with_answers: bool = False) -> list[dict]:
        """Questions for the reader. Answers and explanations stay on the server until the quiz is submitted."""
        out = []
        for x in self.store.list_quiz(cid, module=mid):
            q = dict(x["q"])
            if not with_answers:
                q.pop("answer", None)
                q.pop("why", None)
            out.append({"id": x["id"], "lesson": x["lesson"], "module": x["module"], **q})
        return out

    def submit(self, cid: str, answers: dict[str, int]) -> dict:
        """Score answers {question id: chosen option}. Saves each lesson's quiz score; returns per-question results with the explanation."""
        rows = {x["id"]: x for x in self.store.list_quiz(cid)}
        results, per_lesson = [], {}
        for qid, choice in answers.items():
            x = rows.get(qid)
            if x is None:
                raise NotFound(f"no question {qid!r} in this course")
            try:
                choice = int(choice)
            except (TypeError, ValueError):
                raise Conflict("An answer must be the number of an option.") from None
            ok = choice == x["q"]["answer"]
            results.append({"id": qid, "lesson": x["lesson"], "correct": ok, "answer": x["q"]["answer"], "why": x["q"]["why"]})
            per_lesson.setdefault(x["lesson"], []).append(ok)
        for lid, oks in per_lesson.items():
            if lid:
                self.store.save_progress(cid, lid, quiz_score=round(sum(oks) / len(oks), 2))
        total = len(results)
        return {"score": round(sum(r["correct"] for r in results) / total, 2) if total else 0.0, "correct": sum(r["correct"] for r in results), "total": total, "results": results}

    # ---- cards -----------------------------------------------------------------------------------------------------
    def due(self, cid: str | None = None, limit: int = 50, now: datetime.datetime | None = None) -> list[dict]:
        now = now or datetime.datetime.now(datetime.UTC)
        return self.store.list_cards(cid, due_before=now.isoformat(), limit=limit)

    def grade(self, kid: str, grade: str, now: datetime.datetime | None = None) -> dict:
        card = self.store.get_card(kid)
        try:
            fields = grade_card(card, grade, now)
        except ValueError:
            raise Conflict("Grade a card as again, hard, good or easy.") from None
        self.store.update_card(kid, **fields)
        return {**card, **fields}

    # ---- mastery ---------------------------------------------------------------------------------------------------
    def weak_lessons(self, cid: str, limit: int = 5) -> list[dict]:
        """Lessons the learner is shakiest on: low quiz score or cards they keep missing. Lowest mastery first; lessons with no signal are left out."""
        prog = self.store.get_progress(cid)
        cards: dict[str, list[dict]] = {}
        for c in self.store.list_cards(cid, limit=1000):
            cards.setdefault(c["lesson"], []).append(c)
        out = []
        for les in self.store.list_lessons(cid, with_sections=False):
            signals = []
            qs = prog.get(les["id"], {}).get("quiz_score")
            if qs is not None:
                signals.append(float(qs))
            cs = [c for c in cards.get(les["id"], []) if c["reps"] or c["lapses"]]
            if cs:
                signals.append(max(0.0, min(1.0, sum((c["ease"] - 1.3) / 1.2 - 0.15 * c["lapses"] for c in cs) / len(cs))))
            if signals:
                out.append({"lesson": les["id"], "title": les["title"], "mastery": round(sum(signals) / len(signals), 2)})
        out = [x for x in out if x["mastery"] < 0.7]
        return sorted(out, key=lambda x: x["mastery"])[:limit]
