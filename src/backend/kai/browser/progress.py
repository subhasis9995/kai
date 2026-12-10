"""Progress detector for browser runs (PB-18 / BF-C4): notices a run going in circles on a page that does not change.

The loop's own stall rule only fires on the SAME action three times in a row. This one also catches the same action
three times with other steps in between, and endless looking (snapshot/find/read) at an unchanged page. A page "changes" when
its snapshot text changes (ref numbers ignored, scroll position included). Typing into several fields without looking is
never a stall, and any navigation starts a fresh page."""
import hashlib
import json
import re
from collections import Counter

from ..agent_loop import Act

OBSERVERS = {"browser_snapshot", "browser_read", "browser_find", "browser_screenshot", "browser_console_log",
             "browser_network_log", "browser_tabs_list", "browser_wait_idle", "look_at_page"}
FINGERPRINT_TOOLS = {"browser_snapshot", "browser_read"}
NEW_PAGE = {"browser_open", "browser_back", "browser_forward", "browser_reload", "browser_tab_new", "browser_tab_switch",
            "browser_tab_close", "browser_attach"}
_REF = re.compile(r"\[e\d+\]")
_REF_WORD = re.compile(r"\be\d+\b")


class PageProgress:
    def __init__(self, repeat_limit: int = 3, observe_limit: int = 3):
        self.repeat_limit, self.observe_limit = repeat_limit, observe_limit
        self.tally: Counter = Counter()      # whole run, for the summary shown to the user
        self.reset()

    def reset(self) -> None:
        """Forget the per-page counters (a stronger model gets a fresh chance); the tally of what was tried stays."""
        self.fp: str | None = None
        self.counts: Counter = Counter()
        self.obs_streak = 0

    # ---- helpers
    @staticmethod
    def fingerprint(text: str) -> str:
        t = _REF_WORD.sub("e#", _REF.sub("[]", text or ""))
        return hashlib.sha1(t[:8000].encode("utf-8", "replace")).hexdigest()[:16]

    @staticmethod
    def _key(act: Act) -> str:
        args = {k: v for k, v in (act.args or {}).items() if k != "session_id"}
        return f"{act.tool} {json.dumps(args, sort_keys=True, default=str)}"

    @staticmethod
    def _label(act: Act) -> str:
        args = {k: v for k, v in (act.args or {}).items() if k not in ("session_id", "mode")}
        bits = ", ".join(f"{k}={str(v)[:30]}" for k, v in list(args.items())[:2])
        return f"{act.tool}({bits})" if bits else act.tool

    # ---- the two questions the loop asks
    def check(self, act: Act) -> str | None:
        """Why this next action should not run, or None. Called BEFORE executing it."""
        if act.tool in OBSERVERS and self.fp is not None and self.obs_streak >= self.observe_limit:
            return f"I keep looking at the same page ({self.obs_streak} looks in a row and nothing new)"
        done = self.counts.get(self._key(act), 0)
        if done + 1 >= self.repeat_limit and act.tool not in NEW_PAGE:
            return f"{act.tool} was already tried {done} times on a page that did not change"
        return None

    def observe(self, act: Act, text: str) -> None:
        """Record an executed action and what it returned."""
        key = self._key(act)
        self.tally[self._label(act)] += 1
        if act.tool in NEW_PAGE:
            self.reset()
            return
        if act.tool in FINGERPRINT_TOOLS:
            new = self.fingerprint(text)
            if new != self.fp:
                self.fp, self.counts, self.obs_streak = new, Counter(), 0   # first look at a page, or it changed
                return
            self.counts[key] += 1
            self.obs_streak += 1
            return
        self.counts[key] += 1
        if act.tool in OBSERVERS:
            if self.fp is not None:
                self.obs_streak += 1
        else:
            self.obs_streak = 0          # something was done: the next look is a fresh question

    def summary(self) -> str:
        if not self.tally:
            return "nothing yet"
        return ", ".join(f"{label} x{n}" if n > 1 else label for label, n in self.tally.most_common(8))

    @classmethod
    def from_history(cls, history: list[str], **kw) -> "PageProgress":
        """Rebuild the state from a run's ACTION/RESULT history, so a resumed run does not forget what it already tried."""
        p = cls(**kw)
        pending: Act | None = None
        for line in history:
            if line.startswith("ACTION "):
                head, _, rest = line[len("ACTION "):].partition(" ")
                try:
                    args = json.loads(rest) if rest.strip() else {}
                except ValueError:
                    args = {}
                pending = Act(head, args if isinstance(args, dict) else {})
            elif line.startswith("RESULT") and pending is not None:
                p.observe(pending, line[len("RESULT"):].strip())
                pending = None
        return p
