"""Freshness (PF-*): the brain must not answer live or recent facts from model memory.

Pure helpers used by `Cognition`: a date anchor for prompts, a rules-first classifier of how fresh an answer must be,
detection of whether a run really fetched anything, reviewer-prose / stale-date detection for drafts, and the
user-facing source line. No I/O here; the fetching itself is always a ToolRegistry tool."""
import datetime
import re
from zoneinfo import ZoneInfo

LIVE, RECENT, STABLE = "live", "recent", "stable"
# Tools that only look inside Kai itself: they cannot make an answer fresh. Anything else that succeeded counts as a fetch.
MEMORY_TOOLS = frozenset({"recall_memory", "scratch_note", "search_docs"})

_LIVE = re.compile(
    r"\b(price|prices|share price|stock price|quote|quotes|exchange rate|interest rate|usd.?inr|score|scores|weather|"
    r"temperature|nifty|sensex|bitcoin|btc|ethereum|petrol|diesel|live (?:price|score|rate|update)s?|right now|"
    r"at the moment|today'?s|todays|tonight|aaj|ajker|ekhon|daam)\b|আজ|এখন|দাম|দর", re.I)
_RECENT = re.compile(
    r"\b(latest|recent|recently|news|newest|current (?:price|ceo|rate|status|version|president|prime minister|pm|champion)|"
    r"who is the (?:ceo|cto|cfo|md|president|prime minister|pm|chairman)|this (?:week|month|year)|yesterday|"
    r"results?|release[ds]?|updates?|announced|just now|2025|2026)\b", re.I)
# Transport schedules change (new trains, cancelled buses, fares): "trains from Howrah to Puri" must be fetched, never recalled.
# Needs a travel word AND a route/service word, so "train a model" stays stable.
_TRAVEL = re.compile(r"\b(bus|buses|trains?|flights?|ferry|ferries|volvo)\b|বাস|ট্রেন", re.I)
_TRAVEL_CTX = re.compile(r"\b(from|to|between|service|services|timings?|timetable|schedules?|fares?|tickets?|routes?)\b|থেকে", re.I)
_AMBIGUOUS = re.compile(r"\b(how much|how many|who is|who won|when is|when does|kitna|koto)\b", re.I)

_REVIEW = re.compile(
    r"(must be revised|the (?:draft|response|answer) (?:must|should|needs to) be|draft answer|candidate response|"
    r"not grounded in|are hallucinated|hallucination|unverified claims?|the query asks|epistemic)", re.I)
_YEAR = re.compile(r"(?:current date|today|right now|this year)\D{0,24}\(?\b(20\d\d)\b", re.I)
_URL = re.compile(r"https?://[^\s)\]>\"']+")
_ERR = re.compile(r"^(?:ERROR|error|Error|could not|no results)", re.I)


def now_ist(now: datetime.datetime | None = None) -> datetime.datetime:
    return (now or datetime.datetime.now(datetime.UTC)).astimezone(ZoneInfo("Asia/Kolkata"))


def today_line(now: datetime.datetime | None = None) -> str:
    """The date anchor injected into the agent and critic prompts (PF-01)."""
    n = now_ist(now)
    return (f"Today is {n:%Y-%m-%d} ({n:%A}), local time {n:%H:%M} IST. This is the real current date; your training data is "
            "older. Never answer prices, rates, scores, news or other time-sensitive facts from memory - fetch them first.")


def classify(goal: str, ask=None) -> str:
    """`live` = needs a fetch from this very run; `recent` = needs a fetch too (news, who-holds-a-post);
    `stable` = may be answered from knowledge. Rules first; `ask(goal) -> str` (a cheap local model) only for ambiguous wording."""
    g = goal or ""
    if _LIVE.search(g):
        return LIVE
    if _RECENT.search(g) or is_travel(g):
        return RECENT
    if ask is not None and _AMBIGUOUS.search(g):
        try:
            v = str(ask(g)).strip().lower()
        except Exception:  # noqa: BLE001 - classification must never block an answer
            return STABLE
        return v if v in (LIVE, RECENT) else STABLE
    return STABLE


def is_travel(text: str) -> bool:
    """A bus/train/flight question about a route or service (schedules are live data)."""
    return bool(_TRAVEL.search(text or "") and _TRAVEL_CTX.search(text or ""))


def fetches(history: list[str]) -> list[tuple[str, str]]:
    """(tool, result text) for every successful fetch-tool call in a run's history."""
    out, tool = [], None
    for line in history:
        if line.startswith("ACTION "):
            tool = line.split(" ", 2)[1]
        elif line.startswith("RESULT ") and tool:
            body = line[len("RESULT "):].strip()
            if tool not in MEMORY_TOOLS and body and not _ERR.match(body):
                out.append((tool, body))
            tool = None
    return out


def fetched(history: list[str]) -> bool:
    return bool(fetches(history))


def looks_like_review(text: str, today: datetime.date | None = None) -> bool:
    """A critic's own notes (or text that contradicts the real date) must never be shown as the answer (PF-02/PF-22)."""
    t = text or ""
    if _REVIEW.search(t):
        return True
    if today is not None:
        for m in _YEAR.finditer(t):
            if int(m.group(1)) != today.year:
                return True
    return False


def source_of(history: list[str]) -> str:
    """First URL found in the most recent fetch result, else the tool name."""
    got = fetches(history)
    if not got:
        return ""
    tool, body = got[-1]
    m = _URL.search(body)
    return m.group(0).rstrip(".,") if m else tool


def source_url(history: list[str]) -> str:
    """Newest URL in any fetch result of this run ("" when no fetch returned one)."""
    for _, body in reversed(fetches(history)):
        m = _URL.search(body)
        if m:
            return m.group(0).rstrip(".,")
    return ""


def source_line(history: list[str], now: datetime.datetime | None = None) -> str:
    """'(Source: <url>, fetched ...)' - only a real URL is cited; a bare tool name is not a source the user can open
    (chat c6ab9104553a showed a dead "[1]" for "Source: web_search")."""
    n = now_ist(now)
    url = source_url(history)
    if url:
        return f"(Source: {url}, fetched {n:%Y-%m-%d %H:%M} IST)"
    got = fetches(history)
    via = f" via {got[-1][0].replace('_', ' ')}" if got else ""
    return f"(Fetched {n:%Y-%m-%d %H:%M} IST{via})"


def cited(text: str) -> bool:
    return bool(re.search(r"\b(source|as of|fetched)\b", text or "", re.I)) or bool(_URL.search(text or ""))


def no_fetch_text(goal: str) -> str:
    return ("I could not fetch live data for this right now, so I will not guess. "
            "Please try again in a moment, or open a finance site for the current figure.")
