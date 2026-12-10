"""Model calls for the study pipeline (ADR-016 D6): tiers, JSON retries and the per-course money meter.

Every call goes through the shared gateway (`kind`, `feature="study"`, `ref=<course id>`), so the usage ledger and audit stay the one record.
The meter only exists to stop a course at its cap: it prices the reply's token counts with a rough table; the ledger holds the real figures."""
import json
import logging
import re
from collections.abc import Callable

from ..errors import AppError, BudgetStop

log = logging.getLogger("kai.study")
PRICE_PER_M = {"claude": (3.0, 15.0), "gemini": (1.25, 5.0), "local": (0.0, 0.0)}   # (input, output) USD per million tokens
FEATURE = "study"
ENGINES = ("auto", "claude", "local")


def tiers_for(engine: str, default: tuple) -> tuple:
    """Model tiers to try for a stage. `claude`/`local` pin one tier (a failure is reported, not hidden behind the other); anything else keeps the stage default."""
    return (engine,) if engine in ("claude", "local") else default


def reply_cost(reply) -> float:
    tin, tout = PRICE_PER_M.get(getattr(reply, "tier", "local"), (0.0, 0.0))
    return (getattr(reply, "in_tokens", 0) * tin + getattr(reply, "out_tokens", 0) * tout) / 1_000_000


class Meter:
    """Money spent by one course against its cap. `cap` 0 means no cap."""

    def __init__(self, cap: float = 0.0, spent: float = 0.0, on_charge: Callable[[float], None] | None = None):
        self.cap, self.spent, self.on_charge = float(cap), float(spent), on_charge

    @property
    def exhausted(self) -> bool:
        return self.cap > 0 and self.spent >= self.cap

    def charge(self, usd: float) -> None:
        self.spent += usd
        if self.on_charge is not None and usd:
            self.on_charge(usd)

    def check(self) -> None:
        if self.exhausted:
            raise BudgetStop("The course reached its spending limit.", "Raise the study budget in Settings to continue.")


class StudyLLM:
    def __init__(self, gateway, feature: str = FEATURE):
        self.gw, self.feature = gateway, feature

    async def ask(self, kind: str, prompt: str, *, tier: str = "claude", ref: str = "", meter: Meter | None = None):
        if meter is not None:
            meter.check()
        reply = await self.gw.ask(kind, prompt, tier=tier, ref=ref, feature=self.feature)
        if meter is not None:
            meter.charge(reply_cost(reply))
        return reply

    async def ask_json(self, kind: str, prompt: str, parse: Callable[[str], object | None], *, tiers: tuple = ("local", "claude"), tries: int = 2,
                       ref: str = "", meter: Meter | None = None, notes: list | None = None, nudge: str = ""):
        """Ask until `parse(text)` returns something (not None): `tries` per tier, then the next tier. A tier that is down is skipped.
        Returns (value, tier) or (None, None). A spending-limit stop propagates: the pipeline ends the course cleanly."""
        notes = notes if notes is not None else []
        for tier in tiers:
            for attempt in range(1, tries + 1):
                try:
                    reply = await self.ask(kind, prompt if attempt == 1 else prompt + "\n\n" + (nudge or "Your last answer was not valid JSON in the required shape. Return only the JSON."),
                                           tier=tier, ref=ref, meter=meter)
                except BudgetStop:
                    raise
                except AppError as e:
                    notes.append(f"{tier} model unavailable: {e.message}")
                    break
                value = parse(reply.text)
                if value is not None:
                    return value, tier
                notes.append(f"{tier} model returned an unusable answer (try {attempt}).")
        return None, None


def extract_json(text: str):
    """The first JSON object or array in a model reply (fences and chatter around it are ignored); None when there is none."""
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    for open_c, close_c in (("{", "}"), ("[", "]")):
        i, j = t.find(open_c), t.rfind(close_c)
        if 0 <= i < j:
            try:
                return json.loads(t[i:j + 1])
            except ValueError:
                continue
    return None
