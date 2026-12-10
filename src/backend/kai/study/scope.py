"""Scope stage (PST-04, PST-10 / ST-3.1): turn "I want to study X" into subject, mode, level, language and goal.

The subject is cleaned in code before it reaches any prompt. A small local model reads the request first, the big model only when the local
one cannot give usable JSON; if neither can, plain rules still produce a scope, so a course never fails to start because a model was down.
When mode and level are both unknown, or the subject is empty, the scope carries one question (a `choices` block) instead of guessing."""
import re
from dataclasses import dataclass, field

from .. import prompts
from ..taint import wrap_untrusted
from .llm import Meter, StudyLLM, extract_json

MODES = ("technical", "general", "exam")
LEVELS = ("beginner", "intermediate", "advanced")
SUBJECT_MAX = 80
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
# A request wrapped around the subject: "I want to study X", "teach me X", "make a course on X", Bengali "X শিখতে চাই" ...
_LEAD = re.compile(
    r"^\s*(?:hey|hi|hello|please|kai|ok|okay)?[\s,]*(?:i\s+(?:want|need|would like|wanna|have)\s+to\s+(?:study|learn|understand|master|revise|read about)|"
    r"(?:can|could|will)\s+you\s+(?:please\s+)?(?:teach|help me (?:learn|study|understand))(?:\s+me)?|let'?s\s+(?:study|learn)|teach\s+me|help\s+me\s+(?:learn|study|understand)|"
    r"(?:make|give|create|prepare|write|build|generate|do)\s+(?:me\s+)?(?:a\s+|an\s+)?(?:full\s+|complete\s+|detailed\s+|deep\s+)?(?:course|study material|study guide|study plan|study|notes|tutorial|learning (?:path|material))\s+(?:on|about|for|of)|"
    r"study\s+material\s+(?:on|about|for)|explain)\s*(?:about|on|how|:)?\s*", re.I)
_TAIL = re.compile(r"\s*(?:from\s+scratch|for\s+beginners?|in\s+(?:depth|detail)|please|thanks?|thank you)\W*$", re.I)
_BN_TAIL = re.compile(r"\s*(?:শিখতে চাই|শিখতে চাচ্ছি|শিখব|পড়াও|পড়তে চাই|বুঝতে চাই|সম্পর্কে শেখাও|শেখাও)\W*$")
_INJECT = re.compile(r"(ignore (?:all |any |the )?(?:previous|above|prior)|system prompt|you are now|disregard|reveal your|<<<|>>>|```)", re.I)
_TECH = re.compile(r"\b(code|coding|program\w*|python|java\w*|typescript|rust|golang|c\+\+|sql|api|apis|docker|kubernetes|linux|git|react|node|algorithm\w*|data structure\w*|"
                   r"machine learning|ml|ai|llm|neural|network\w*|database\w*|cloud|aws|devops|software|math\w*|calculus|algebra|statistic\w*|physics|chemistry|circuit\w*|"
                   r"security|crypto\w*|compiler|operating system|agents?|agentic|vertex|gcp|google cloud|azure|bedrock|sdk|framework|kafka|terraform|"
                   r"kubernetes|serverless|microservices?|engine|rag|embeddings?|vector|mcp|langgraph|langchain|adk|openai|anthropic|gemini|claude)\b", re.I)
_EXAM = re.compile(r"\b(exam|test|interview|quiz|board|jee|neet|upsc|gate|cat|sat|gre|certification|certificate|revision|revise)\b", re.I)
_LEVEL_WORDS = (
    ("beginner", re.compile(r"\b(beginner|basics?|basic|from scratch|zero|new to|never (?:learned|studied)|introduction|intro|starter|novice)\b", re.I)),
    ("advanced", re.compile(r"\b(advanced|expert|deep dive|in[- ]depth|internals|master\w*)\b", re.I)),
    ("intermediate", re.compile(r"\b(intermediate|some experience|already know|refresher|working knowledge)\b", re.I)),
)
_QUICK = re.compile(r"^\s*(what(?:'s| is| are| does)|who is|when (?:did|was)|how (?:do|can|to) i|why is|where is)\b", re.I)
_STUDY_VERB = re.compile(r"\b(study|learn|course|teach|syllabus|curriculum|study material|master|revise|lessons?|notes on|from scratch|শিখ|পড়)\b", re.I)


_CARE = (
    ("medical", re.compile(r"(?i)\b(medic\w*|disease\w*|symptom\w*|diagnos\w*|therap\w*|drug\w*|dosage|dose|surgery|cancer|diabet\w*|infection\w*|vaccin\w*|pharma\w*|clinical|nutrition|mental health|anxiety|depression)\b|চিকিৎসা|রোগ|ওষুধ")),
    ("legal", re.compile(r"(?i)\b(law|laws|legal|lawsuit|litigation|contract law|court|visa|immigration|copyright|patent|trademark|tenancy|divorce|criminal)\b|আইন|মামলা")),
    ("financial", re.compile(r"(?i)\b(invest\w*|stocks?|shares?|mutual funds?|trading|crypto\w*|bitcoin|loan\w*|mortgage|insurance|retirement|portfolio|tax|taxes|forex|options trading|wealth)\b|বিনিয়োগ|শেয়ার")),
)
CARE_TEXT = {"medical": "This course is for learning, not medical advice. Check anything about your own health with a qualified doctor.",
             "legal": "This course is for learning, not legal advice. Laws differ by place and change; check your own situation with a qualified lawyer.",
             "financial": "This course is for learning, not financial advice. Check decisions about your own money with a licensed adviser."}


def sensitive_kind(text: str) -> str:
    """`medical`, `legal` or `financial` when the subject is one where advice could hurt; the course then carries a standing notice."""
    for name, rx in _CARE:
        if rx.search(text or ""):
            return name
    return ""


def detect_lang(text: str) -> str:
    """`bn` when a good share of the letters are Bengali script, else `en`."""
    letters = [c for c in text or "" if c.isalpha()]
    if not letters:
        return "en"
    bn = sum(1 for c in letters if "ঀ" <= c <= "৿")
    return "bn" if bn / len(letters) >= 0.3 else "en"


def clean_subject(text: str) -> str:
    """The thing to study, out of a request: wrapper words, control characters and instruction-looking text removed, capped. '' when nothing is left."""
    t = _CTRL.sub(" ", str(text or ""))
    t = " ".join(t.split())
    if _INJECT.search(t):
        t = _INJECT.sub(" ", t)
        t = " ".join(t.split())
    for _ in range(2):
        t = _LEAD.sub("", t, count=1).strip()
        t = _TAIL.sub("", t).strip()
        t = _BN_TAIL.sub("", t).strip()
    t = t.strip(" \t\"'`.,;:!?-")
    return t[:SUBJECT_MAX].strip()


def _mode_of(text: str) -> str:
    if _EXAM.search(text):
        return "exam"
    if _TECH.search(text):
        return "technical"
    return ""


def _level_of(text: str) -> str:
    for name, rx in _LEVEL_WORDS:
        if rx.search(text):
            return name
    return ""


@dataclass
class Scope:
    subject: str = ""
    mode: str = ""
    level: str = ""
    lang: str = "en"
    goal: str = ""
    hours: float = 0.0
    quick: bool = False
    by: str = "rules"
    level_said: bool = False                            # the user named a level (PR-04: never override it)
    questions: list = field(default_factory=list)       # `choices` blocks to ask the user before the course starts
    notes: list = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return bool(self.subject) and not self.questions and not self.quick

    def as_dict(self) -> dict:
        return {"subject": self.subject, "mode": self.mode, "level": self.level, "lang": self.lang, "goal": self.goal, "hours": self.hours,
                "quick": self.quick, "by": self.by, "questions": self.questions, "level_said": self.level_said}


def heuristic_scope(text: str) -> Scope:
    subject = clean_subject(text)
    sc = Scope(subject=subject, mode=_mode_of(text), level=_level_of(text), lang=detect_lang(text), by="rules")
    sc.quick = bool(_QUICK.match(text or "")) and not _STUDY_VERB.search(text or "")
    return sc


def _parse(text: str) -> dict | None:
    d = extract_json(text)
    return d if isinstance(d, dict) and "subject" in d else None


def _norm(v, allowed: tuple) -> str:
    v = str(v or "").strip().lower()
    return v if v in allowed else ""


def questions_for(sc: Scope) -> list[dict]:
    """The single question to ask, as an answer-view `choices` block, when the scope is not clear enough to start."""
    if not sc.subject:
        return [{"type": "choices", "id": "subject", "prompt": "What would you like to study?", "options": []}]
    if not sc.mode and not sc.level:
        return [{"type": "choices", "id": "style", "prompt": f"How should I teach {sc.subject}?",
                 "options": [{"label": "Complete beginner, technical", "value": "technical:beginner"},
                             {"label": "I work with it, go deeper", "value": "technical:intermediate"},
                             {"label": "Plain-language overview", "value": "general:beginner"},
                             {"label": "Exam or interview prep", "value": "exam:intermediate"}]}]
    return []


async def scope_request(llm: StudyLLM, text: str, *, history: str = "", defaults: dict | None = None, ref: str = "", meter: Meter | None = None) -> Scope:
    """Scope a study request. Never raises for a model failure; `meter` stops the call only at a spending limit."""
    text = str(text or "")
    base = heuristic_scope(text)
    prompt = prompts.render(prompts.load("study.scope"), request=wrap_untrusted("user_request", text[:600]), history=wrap_untrusted("chat", (history or "")[-1200:]))
    notes: list = []
    data, tier = await llm.ask_json("study_scope", prompt, _parse, tiers=("local", "claude"), ref=ref, meter=meter, notes=notes)
    sc = Scope(lang=detect_lang(text), notes=notes)
    if data is not None:
        sc.by = tier or "local"
        sc.subject = clean_subject(data.get("subject") or "") or base.subject
        sc.mode = _norm(data.get("mode"), MODES) or base.mode
        sc.level = _norm(data.get("level"), LEVELS) or base.level
        sc.goal = str(data.get("goal") or "")[:300]
        sc.quick = bool(data.get("quick")) and not _STUDY_VERB.search(text)
        try:
            sc.hours = max(0.0, min(float(data.get("hours") or 0), 200.0))
        except (TypeError, ValueError):
            sc.hours = 0.0
    else:
        sc.subject, sc.mode, sc.level, sc.quick = base.subject, base.mode, base.level, base.quick
    d = defaults or {}
    sc.mode = sc.mode or _norm(d.get("mode"), MODES)
    sc.level = sc.level or _norm(d.get("level"), LEVELS)
    sc.level_said = bool(sc.level)
    if sc.mode and not sc.level:
        sc.level = "beginner"          # a known kind of subject with no stated level starts at the beginning; the user can change it from the course screen
    sc.questions = [] if sc.quick else questions_for(sc)
    if sc.questions and sc.subject and sc.questions[0]["id"] == "style":
        sc.notes.append("asked for mode and level")
    return sc


def apply_choice(sc: Scope, value: str) -> Scope:
    """The user's answer to the `style` question ("technical:beginner")."""
    mode, _, level = str(value or "").partition(":")
    sc.mode = _norm(mode, MODES) or sc.mode or "general"
    sc.level = _norm(level, LEVELS) or sc.level or "beginner"
    sc.level_said = True
    sc.questions = []
    return sc
