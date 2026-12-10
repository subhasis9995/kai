"""Scope stage for Technical Blog Writer (BW-3 / PBW-04).

Extracts and cleans topic, classifies blog type (tutorial, deep_dive, architecture,
postmortem, benchmark), detects stack, audience, and generates clean kebab-case slug.
"""

import re
from dataclasses import dataclass

BLOG_TYPES = ("tutorial", "deep_dive", "architecture", "postmortem", "benchmark")
AUDIENCES = ("engineers", "architects", "tech_leads", "all")

_LEAD = re.compile(
    r"^\s*(?:hey|hi|hello|please|kai|ok|okay)?[\s,]*(?:write|create|draft|generate|prepare|build)\s+(?:me\s+)?"
    r"(?:(?:a|an)\s+)?(?:technical\s+|deep\s+dive\s+|detailed\s+)*(?:blog|blog\s+post|article|medium\s+post|deep\s+dive|tutorial|guide)?\s*"
    r"(?:on|about|for|explaining)?\s*",
    re.I,
)
_BN_TAIL = re.compile(r"\s*(?:সম্পর্কে\s+একটি\s+ব্লগ\s+লেখো|ব্লগ\s+লেখো|নিয়ে\s+লেখো|সম্পর্কে\s+লেখো)\W*$", re.I)
_INJECT = re.compile(r"(ignore (?:all |any |the )?(?:previous|above|prior)|system prompt|disregard|reveal your)", re.I)

_STACK_PATTERNS = [
    ("Python", r"\b(python|fastapi|django|flask|pytorch|numpy|pandas)\b"),
    ("Java", r"\b(java|spring|spring\s+boot|jvm|hibernate)\b"),
    ("Go", r"\b(go|golang|goroutine\w*|gin)\b"),
    ("Rust", r"\b(rust|tokio|actix|cargo)\b"),
    ("TypeScript", r"\b(typescript|ts|node|nodejs|react|next\.?js|vue|angular)\b"),
    ("Kafka", r"\b(kafka|event\s+stream\w*|producer|consumer\s+group)\b"),
    ("Kubernetes", r"\b(k8s|kubernetes|helm|pod|container\w*)\b"),
    ("Docker", r"\b(docker|container\w*)\b"),
    ("Postgres", r"\b(postgres|postgresql|psql|sql)\b"),
    ("Redis", r"\b(redis|cache|caching)\b"),
    ("Linux", r"\b(linux|kernel|epoll|ebpf|systemd)\b"),
]


def clean_topic(text: str) -> str:
    """Strips conversational leads, Bengali suffixes, and dangerous prompt injection tokens."""
    t = (text or "").strip()
    t = _INJECT.sub("", t)
    t = _LEAD.sub("", t).strip()
    t = _BN_TAIL.sub("", t).strip()
    return t or (text or "").strip()


def slugify(text: str) -> str:
    """Converts a topic string into a clean kebab-case slug for folder and file paths."""
    s = text.lower()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"[\s_]+", "-", s).strip("-")
    return s[:60] or "technical-blog"


def classify_blog_type(text: str) -> str:
    """Classifies blog type according to patterns in the request."""
    t = text.lower()
    if any(k in t for k in ("step by step", "tutorial", "guide", "how to", "build a", "implementing")):
        return "tutorial"
    if any(k in t for k in ("postmortem", "incident", "outage", "root cause", "what went wrong")):
        return "postmortem"
    if any(k in t for k in ("vs", "compare", "benchmark", "trade-off", "which is better")):
        return "benchmark"
    if any(k in t for k in ("architecture", "design", "system design", "pattern", "at scale", "high scale")):
        return "architecture"
    return "deep_dive"


def extract_stack(text: str) -> str:
    """Extracts known languages and platforms from text into comma-separated list."""
    found = []
    for name, pattern in _STACK_PATTERNS:
        if re.search(pattern, text, re.I):
            found.append(name)
    return ", ".join(found)


def extract_audience(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("architect", "enterprise")):
        return "architects"
    if any(k in t for k in ("lead", "leadership", "manager")):
        return "tech_leads"
    return "engineers"


@dataclass
class BlogScope:
    topic: str
    slug: str
    blog_type: str = "deep_dive"
    stack: str = ""
    audience: str = "engineers"
    use_case: str = ""
    scale: str = ""


def scope_blog(request_text: str) -> BlogScope:
    topic = clean_topic(request_text)
    slug = slugify(topic)
    btype = classify_blog_type(request_text)
    stack = extract_stack(request_text)
    audience = extract_audience(request_text)
    return BlogScope(topic=topic, slug=slug, blog_type=btype, stack=stack, audience=audience)
