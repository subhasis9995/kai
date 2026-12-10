"""User profile (A-P): city, languages (English/Bengali), interests, briefing time, tone. Stored in `setting`."""
import dataclasses
import datetime
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import aio
from .errors import Validation
from .identity import Identity

LANGS = {"en": "English", "bn": "Bengali"}
TONES = {"warm", "concise", "formal", "playful"}
_BN = re.compile("[ঀ-৿]")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@dataclass
class Profile:
    name: str = ""
    city: str = ""
    state: str = ""
    country: str = "India"
    timezone: str = "Asia/Kolkata"
    languages: list = field(default_factory=lambda: ["en", "bn"])
    brief_language: str = "en"
    interests: list = field(default_factory=list)
    topics: list = field(default_factory=lambda: ["local", "politics", "business", "tech", "ai"])
    brief_time: str = "07:30"
    tone: str = "warm"


def detect_lang(text: str) -> str:
    return "bn" if _BN.search(text or "") else "en"


def _str(v, key, limit=80):
    v = str(v).strip()
    if len(v) > limit:
        raise Validation(f"{key} is too long (max {limit}).")
    return v


def _list(v, key):
    if not isinstance(v, list):
        raise Validation(f"{key} must be a list.")
    out = [str(x).strip() for x in v if str(x).strip()]
    if len(out) > 30 or any(len(x) > 60 for x in out):
        raise Validation(f"{key} has too many or too long entries.")
    return out


def _validate(d: dict) -> dict:
    known = {f.name for f in dataclasses.fields(Profile)}
    if set(d) - known:
        raise Validation("Unknown profile field(s): " + ", ".join(sorted(set(d) - known)))
    out = {}
    for k, v in d.items():
        if k in ("name", "city", "state", "country"):
            out[k] = _str(v, k)
        elif k == "timezone":
            try:
                ZoneInfo(str(v))
            except (ZoneInfoNotFoundError, ValueError, KeyError) as e:
                raise Validation(f"Unknown timezone: {v}", "Use an IANA name such as Asia/Kolkata.") from e
            out[k] = str(v)
        elif k in ("languages",):
            langs = _list(v, k)
            if not langs or set(langs) - set(LANGS):
                raise Validation("languages must be a non-empty subset of: en, bn.")
            out[k] = langs
        elif k == "brief_language":
            if v not in LANGS:
                raise Validation("brief_language must be en or bn.")
            out[k] = v
        elif k in ("interests", "topics"):
            out[k] = _list(v, k)
        elif k == "brief_time":
            if not _HHMM.match(str(v)):
                raise Validation("brief_time must be HH:MM (24h).", "Example: 07:30")
            out[k] = str(v)
        elif k == "tone":
            if v not in TONES:
                raise Validation("tone must be one of: " + ", ".join(sorted(TONES)))
            out[k] = v
    return out


class ProfileStore:
    KEY = "profile"

    def __init__(self, store):
        self.st = store

    def get(self) -> Profile:
        saved = self.st.get_setting(self.KEY, {}) or {}
        known = {f.name for f in dataclasses.fields(Profile)}
        return Profile(**{k: v for k, v in saved.items() if k in known})

    def update(self, changes: dict) -> Profile:
        clean = _validate(changes)  # raises before anything is written
        merged = {**dataclasses.asdict(self.get()), **clean}
        self.st.set_setting(self.KEY, merged)
        return self.get()

    # ---- async twins (never touch sqlite on the loop). The sync methods above stay for callers that run on a worker
    # thread (scheduler lambdas, briefers); they are removed once every caller awaits these.
    async def aget(self) -> Profile:
        saved = await self.st.a.get_setting(self.KEY, {}) or {}
        known = {f.name for f in dataclasses.fields(Profile)}
        return Profile(**{k: v for k, v in saved.items() if k in known})

    async def aupdate(self, changes: dict) -> Profile:
        clean = _validate(changes)  # raises before anything is written
        merged = {**dataclasses.asdict(await self.aget()), **clean}
        await self.st.a.set_setting(self.KEY, merged)
        return await self.aget()

    async def atoday(self, now=None) -> datetime.date:
        now = now or datetime.datetime.now(datetime.UTC)
        return now.astimezone(ZoneInfo((await self.aget()).timezone)).date()

    async def alocal_hour(self, now=None) -> int:
        now = now or datetime.datetime.now(datetime.UTC)
        return now.astimezone(ZoneInfo((await self.aget()).timezone)).hour

    async def acontext(self, today=None, user_text="", lang=None) -> str:
        """Async `context`: the settings reads run on the blocking pool."""
        return await aio.run_blocking(self.context, today, user_text, lang)

    def today(self, now=None) -> datetime.date:
        now = now or datetime.datetime.now(datetime.UTC)
        return now.astimezone(ZoneInfo(self.get().timezone)).date()

    def local_hour(self, now=None) -> int:
        now = now or datetime.datetime.now(datetime.UTC)
        return now.astimezone(ZoneInfo(self.get().timezone)).hour

    def context(self, today=None, user_text="", lang=None) -> str:
        """Short block injected into prompts: who the user is, where, today's date, reply language, tone."""
        p = self.get()
        d = today or self.today()
        place = ", ".join(x for x in (p.city, p.state, p.country) if x)
        lines = [f"Today is {d.isoformat()} ({d.strftime('%A')}).",
                 f"User: {p.name or 'the user'}" + (f", located in {place}." if place else "."),
                 f"Tone: {p.tone}."]
        if p.interests:
            lines.append("Interests: " + ", ".join(p.interests[:10]) + ".")
        if (lang or detect_lang(user_text)) == "bn" and "bn" in p.languages:
            lines.append("The user wrote in Bengali: reply in Bengali (বাংলা) using natural, simple wording.")
        else:
            lines.append("Reply in English unless the user writes in Bengali.")
        persona = self._persona()
        if persona:            # only when the user customised the assistant's name/tone: default prompts stay unchanged
            lines.append(persona)
        return "\n".join(lines)

    def _persona(self) -> str:
        try:
            return Identity(self.st).persona_line()
        except Exception:  # noqa: BLE001 - identity is cosmetic; never break prompt building
            return ""
