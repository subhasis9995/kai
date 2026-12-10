"""The front door's input (PO-02, SPEC-onebrain OB-1): one `Request` shape for every origin.

Slash commands are hints, not routes (OB-10): `/stock Reliance` is the request "Reliance" with the capability `stock_analysis`
pinned; typing "stock analysis of Reliance" must reach the same capability through selection."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

ORIGINS = ("chat", "slash", "button", "channel", "mcp", "routine", "schedule", "watch", "proactive", "task")
ACTORS = ("user", "routine", "scheduler", "system")

# slash word -> (capability hints, mode). Modes change how the brain plans, not which code path runs:
#   ""       normal
#   "fresh"  force a fresh web fetch (/search)
#   "think"  force a model plan, H1 allowed (/think)
#   "admin"  the skill library admin commands (/skill, /skills): edit the brain's own playbooks
SLASH: dict[str, tuple[tuple, str]] = {
    "blog": (("blog_write",), ""),
    "thread": (("thread_capture",), ""),
    "build": (("build_app",), ""),
    "research": (("deep_research",), ""),
    "stock": (("stock_analysis",), ""),
    "study": (("study_course",), ""),
    "mail": (("mail_search",), ""),
    "agenda": (("cal_list",), ""),
    "browse": (("browser_run",), ""),
    "pc": (("host_shell", "host_query"), ""),
    "search": (("web_search",), "fresh"),
    "think": ((), "think"),
    "task": (("code_task",), ""),
    "skill": ((), "admin"),
    "skills": ((), "admin"),
    "agent": ((), "admin"),
    "agents": ((), "admin"),
    "team": (("team_run",), ""),
}
_SLASH = re.compile(r"^/(\w+)(!?)")


def parse_hints(text: str) -> tuple[str, tuple, str, str]:
    """-> (text without the slash word, capability hints, mode, slash word). Unknown slash words are plain text."""
    t = (text or "").strip()
    m = _SLASH.match(t)
    if not m or m.group(1).lower() not in SLASH:
        return t, (), "", ""
    word = m.group(1).lower()
    hints, mode = SLASH[word]
    return t[m.end():].strip(), hints, mode, word


@dataclass
class Request:
    text: str
    origin: str = "chat"
    actor: str = "user"
    session: str | None = None
    hints: tuple = ()
    mode: str = ""
    slash: str = ""
    raw: str = ""
    history: str = ""
    attachments: list = field(default_factory=list)
    parent_run: str | None = None
    interactive: bool = True
    goal_template: str = ""      # background origins: prompts/goals/<name>.md
    meta: dict = field(default_factory=dict)

    @classmethod
    def from_text(cls, text: str, **kw) -> Request:
        body, hints, mode, word = parse_hints(text)
        origin = kw.pop("origin", "slash" if word else "chat")
        return cls(text=body, origin=origin, hints=hints, mode=mode, slash=word, raw=(text or "").strip(), **kw)

    def __post_init__(self):
        if self.origin not in ORIGINS:
            raise ValueError(f"unknown origin {self.origin!r}")
        if self.actor not in ACTORS:
            raise ValueError(f"unknown actor {self.actor!r}")
        if self.actor in ("routine", "scheduler"):
            self.interactive = False
