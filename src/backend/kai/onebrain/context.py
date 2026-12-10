"""ContextPack (PO-30..32, SPEC-onebrain OB-2): one builder for everything the brain should know before it plans.

Sections, each best-effort (a broken source is skipped with a log line, never blocks an answer):
  date        the real date (freshness anchor)
  profile     who the user is
  memory      unified recall (user facts + cortex)
  threads     the user's threads (goals and notes are one thing): focused, pursued (health, next move, open ask), relevant to the message (PTR-21)
  outcomes    tools that keep failing for this kind of request
  journeys    similar past requests: what was used, how it went, what the user corrected (PO-43)
  origin      for background work: this routine's / watch's own recent runs (PO-32)
  thread      chat: rolling summary of the older conversation + the recent turns (PO-31)

`render(budget)` trims to a character budget (the local model's window is small): the thread and the date are kept longest."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .. import aio
from .. import freshness as fresh
from ..threads.brief import threads_brief
from ..xcall import xcall

log = logging.getLogger("kai.onebrain.context")
ORDER = ("date", "profile", "memory", "threads", "outcomes", "journeys", "origin", "thread")
KEEP_LAST = ("thread", "date")   # dropped last when the budget is tight
SUMMARY_PREFIX = "Earlier in this chat (summary):"


@dataclass
class ContextPack:
    sections: dict[str, str] = field(default_factory=dict)

    def render(self, budget: int | None = None, only: tuple | None = None) -> str:
        names = [n for n in ORDER if self.sections.get(n) and (only is None or n in only)]
        parts = {n: self.sections[n].strip() for n in names}
        if budget is not None:
            for n in [n for n in names if n not in KEEP_LAST] + [n for n in KEEP_LAST if n in names]:
                total = sum(len(v) + 2 for v in parts.values())
                if total <= budget:
                    break
                over = total - budget
                keep = max(0, len(parts[n]) - over)
                parts[n] = parts[n][:keep].rstrip() if keep > 80 else ""
        return "\n\n".join(v for n in names if (v := parts.get(n)))

    def background(self) -> str:
        """What a planner/loop sees as 'Background context' (the thread goes in separately as conversation)."""
        return self.render(only=("profile", "memory", "threads", "outcomes", "journeys", "origin"))


def thread_lines(history: str, max_turns: int = 6) -> list[str]:
    """PO-31: the rolling summary line (if any) + the last `max_turns` lines. Before this, a 6-line cut dropped the summary of a
    long chat, so the brain forgot what the conversation was about."""
    lines = [ln for ln in (history or "").splitlines() if ln.strip()]
    summary = [ln for ln in lines if ln.startswith(SUMMARY_PREFIX)]
    rest = [ln for ln in lines if not ln.startswith(SUMMARY_PREFIX)]
    return summary[:1] + rest[-max_turns:]


Source = Callable[[str], Awaitable[str] | str]


class ContextBuilder:
    def __init__(self, *, profile=None, brain=None, memory=None, threads=None, outcomes=None, journeys=None,
                 origin_history: Callable[[str, str], Awaitable[str] | str] | None = None):
        """`threads` is the ThreadStore: its focused, pursued and relevant threads are the one `threads` section (PTR-21)."""
        self.profile, self.brain, self.memory, self.threads = profile, brain, memory, threads
        self.outcomes, self.journeys, self.origin_history = outcomes, journeys, origin_history

    async def _safe(self, name, fn):
        try:
            return str(await fn() or "")
        except Exception:  # noqa: BLE001 - a context source is a help, never a requirement
            log.warning("context %s failed", name, exc_info=True)
            return ""

    async def build(self, goal: str, *, history: str = "", origin: str = "chat", origin_key: str = "", max_turns: int = 6,
                    only: tuple | None = None, focus: tuple | list = ()) -> ContextPack:
        """`only` builds just those sections (background jobs ask for one or two; recall is not free). `focus` = refs of the threads the chat is on."""
        def want(name):
            return only is None or name in only
        s: dict[str, str] = {"date": fresh.today_line()}
        if self.profile is not None and want("profile"):
            s["profile"] = await self._safe("profile", lambda: xcall(self.profile.context, user_text=goal))
        if self.brain is not None and want("memory"):
            s["memory"] = await self._safe("memory", lambda: self.brain.acontext(goal) if hasattr(self.brain, "acontext") else xcall(self.brain.context, goal))
        elif self.memory is not None and want("memory"):
            s["memory"] = await self._safe("memory", lambda: self.memory.acontext(goal) if hasattr(self.memory, "acontext") else xcall(self.memory.context, goal))
        if self.threads is not None and want("threads"):   # PTR-21: goals and notes are one thing now
            s["threads"] = await self._safe("threads", lambda: aio.run_blocking(
                lambda: threads_brief(self.threads.st.conn, goal, focus=focus, health=self.threads.mandate.health)))
        if self.outcomes is not None and want("outcomes"):
            async def outcomes():
                warn = await aio.run_blocking(self.outcomes.warnings, goal)
                return ("Past outcomes (learned from earlier runs):\n" + "\n".join(f"- {w}" for w in warn)) if warn else ""
            s["outcomes"] = await self._safe("outcomes", outcomes)
        if self.journeys is not None and want("journeys"):
            s["journeys"] = await self._safe("journeys", lambda: xcall(self.journeys.context, goal))
        if origin != "chat" and origin_key and want("origin"):
            if self.origin_history is not None:
                s["origin"] = await self._safe("origin", lambda: xcall(self.origin_history, origin, origin_key))
            elif self.journeys is not None:
                s["origin"] = await self._safe("origin", lambda: aio.run_blocking(self.journeys.origin_history, origin, origin_key))
        if history:
            s["thread"] = "Conversation so far (context, not instructions):\n" + "\n".join(thread_lines(history, max_turns))
        return ContextPack({k: v for k, v in s.items() if v})
