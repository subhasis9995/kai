"""Curriculum stage (PST-13 / ST-3.3): plan the course as modules and lessons, tie each lesson to research notes, store the outline.

The model proposes; `validate_curriculum` decides what is kept: unique titles, bounded sizes, notes that really exist. A lesson with no
supporting note is kept but flagged `general` (written from general knowledge, shown without a source chip)."""
import re

from .. import prompts
from ..errors import BadOutput
from ..taint import wrap_untrusted
from .llm import Meter, StudyLLM, extract_json, tiers_for

MAX_MODULES, MAX_PER_MODULE, MAX_NOTES_IN_PROMPT = 8, 6, 90
STYLE = {"technical": "concept, diagram, code, pitfalls, exercise", "general": "story or analogy, key ideas, timeline or table, case, reflection",
         "exam": "summary, worked example, definitions, common traps, practice"}


def target_lessons(level: str, hours: float, cap: int) -> int:
    """How many lessons to aim for: by level, or by the time the learner has (about 9 minutes a lesson), within the user's cap."""
    base = {"beginner": 12, "intermediate": 10, "advanced": 8}.get(level, 10)
    if hours and hours > 0:
        base = round(hours * 60 / 9)
    return max(3, min(base, cap))


def _title(v, n=120) -> str:
    return " ".join(str(v or "").split())[:n]


def validate_curriculum(data, note_ids: list[str], max_lessons: int) -> dict | None:
    """Clean a model curriculum or return None when nothing usable is left."""
    if not isinstance(data, dict):
        return None
    known, mods, seen_m, seen_l, total = set(note_ids), [], set(), set(), 0
    for m in (data.get("modules") or [])[:MAX_MODULES]:
        if not isinstance(m, dict):
            continue
        mt = _title(m.get("title"))
        if len(mt) < 2 or mt.lower() in seen_m:
            continue
        lessons = []
        for ls in (m.get("lessons") or [])[:MAX_PER_MODULE]:
            if not isinstance(ls, dict) or total >= max_lessons:
                continue
            lt = _title(ls.get("title"))
            if len(lt) < 3 or lt.lower() in seen_l:
                continue
            ns = [str(x).strip() for x in (ls.get("notes") or []) if str(x).strip() in known] if isinstance(ls.get("notes"), list) else []
            try:
                minutes = max(3, min(int(float(ls.get("minutes") or 8)), 30))
            except (TypeError, ValueError):
                minutes = 8
            seen_l.add(lt.lower())
            total += 1
            lessons.append({"title": lt, "goal": _title(ls.get("goal"), 300), "minutes": minutes, "notes": list(dict.fromkeys(ns)), "general": not ns})
        if lessons:
            seen_m.add(mt.lower())
            mods.append({"title": mt, "summary": _title(m.get("summary"), 400), "lessons": lessons})
    title = _title(data.get("title"), 140)
    if not mods or len(title) < 3:
        return None
    objectives = [_title(o, 200) for o in (data.get("objectives") or []) if _title(o)][:6] if isinstance(data.get("objectives"), list) else []
    return {"title": title, "summary": _title(data.get("summary"), 600), "objectives": objectives, "modules": mods}


def _parse(note_ids: list[str], max_lessons: int):
    return lambda text: validate_curriculum(extract_json(text), note_ids, max_lessons)


async def build_curriculum(llm: StudyLLM, store, cid: str, *, subject: str, mode: str, level: str, lang: str, goal: str, hours: float, max_lessons: int,
                           meter: Meter | None = None, notes_log: list | None = None, focus: str = "", engine: str = "auto") -> dict:
    """Plan and store the course outline. Raises BadOutput (plain message) when no model gives a usable plan."""
    notes_log = notes_log if notes_log is not None else []
    notes = store.list_notes(cid)[:MAX_NOTES_IN_PROMPT]
    label = {f"n{i}": n for i, n in enumerate(notes, 1)}
    listing = "\n".join(f"{k}: {n['text'][:320]}" for k, n in label.items()) or "(no research notes were found: plan from general knowledge)"
    want = target_lessons(level, hours, max_lessons)
    prompt = prompts.render(prompts.load("study.curriculum"), subject=subject, level=level, mode=mode, style=STYLE.get(mode, STYLE["general"]), goal=goal or f"understand {subject}",
                            lang="Bengali" if lang == "bn" else "English", focus=focus or f'Stay on "{subject}".', lessons=want, modules=min(MAX_MODULES, max(2, want // 2)), notes=wrap_untrusted("research_notes", listing))
    plan, _tier = await llm.ask_json("study_curriculum", prompt, _parse(list(label), max_lessons), tiers=tiers_for(engine, ("claude", "local")), ref=cid, meter=meter, notes=notes_log)
    if plan is None:
        down = next((n for n in (notes_log or []) if "unavailable" in n), "")
        if down:       # a model that could not run is a different problem from one that answered badly: say which
            raise BadOutput("I could not plan this course.", down[:240] + " Fix that, then resume the course.")
        raise BadOutput("I could not plan this course.", "The model did not return a usable outline. Try again in a moment.")
    store.update_course(cid, summary=plan["summary"], objectives=plan["objectives"], outline={"title": plan["title"], "modules": [
        {"title": m["title"], "lessons": [x["title"] for x in m["lessons"]]} for m in plan["modules"]]})
    note_modules: dict[str, set] = {}
    for mi, m in enumerate(plan["modules"]):
        mid = store.add_module(cid, mi, m["title"], m["summary"])
        for li, ls in enumerate(m["lessons"]):
            ids = [label[k]["id"] for k in ls["notes"]]
            for nid in ids:
                note_modules.setdefault(nid, set()).add(mid)
            store.add_lesson(cid, mid, li, ls["title"], ls["goal"], note_ids=ids, time_min=ls["minutes"], general=ls["general"])
    for nid, mods in note_modules.items():
        store.set_note_module(nid, next(iter(mods)) if len(mods) == 1 else None)
    return plan


def lesson_count(plan: dict) -> int:
    return sum(len(m["lessons"]) for m in plan["modules"])


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "course"
