"""Style profile (A-M2): a short, editable paragraph about how you like to communicate, distilled weekly from your own
messages and known facts. Local only; sent to Claude only when 'share memory with Claude' is on."""
import datetime
import logging
import time

from .errors import AppError, Validation
from .store import dbcall

log = logging.getLogger("kai.style")
MIN_MESSAGES, EVERY_DAYS, MAX_CHARS = 10, 7, 800


class StyleProfile:
    def __init__(self, store, llm, audit, memory):
        self.st, self.llm, self.audit, self.memory = store, llm, audit, memory

    @dbcall
    def get(self) -> str:
        return self.st.get_setting("style.text", "") or ""

    @dbcall
    def locked(self) -> bool:
        return bool(self.st.get_setting("style.locked", False))

    @dbcall
    def set_locked(self, v: bool):
        self.st.set_setting("style.locked", bool(v))

    @dbcall
    def set(self, text: str):
        """User edit. Locks the paragraph so the weekly job never overwrites it."""
        text = (text or "").strip()
        if len(text) > MAX_CHARS:
            raise Validation(f"Style paragraph is too long (max {MAX_CHARS} characters).")
        self.st.set_setting("style.text", text)
        self.st.set_setting("style.locked", bool(text))
        self.audit.record("user", "style.edit", "style", meta={"chars": len(text)})

    @dbcall
    def for_prompt(self, for_claude=False) -> str:
        t = self.get()
        if not t or (for_claude and not self.memory.share_with_claude()):
            return ""
        return "How this user likes to communicate: " + t

    def _recent_user_messages(self, limit=60):
        rows = self.st.conn.execute(
            "select content from chat_message where role='user' and kind='text' and content not like '/%' "
            "order by id desc limit ?", (limit,)).fetchall()
        return [r["content"][:200] for r in reversed(rows)]

    @dbcall
    def distill(self, day: datetime.date, force=False) -> bool:
        """Regenerate the paragraph if due. Returns True when a new paragraph was stored."""
        if self.locked() and not force:
            return False
        last = self.st.get_setting("style.updated")
        if last and not force and (day - datetime.date.fromisoformat(last)).days < EVERY_DAYS:
            return False
        msgs = self._recent_user_messages()
        if len(msgs) < MIN_MESSAGES:
            return False
        facts = "\n".join(f"- {m['text']}" for m in self.memory.list(limit=25))
        prompt = ("Recent messages from the user:\n" + "\n".join(f"- {m}" for m in msgs) +
                  ("\n\nKnown facts:\n" + facts if facts else ""))
        t0 = time.monotonic()
        try:
            text = self.llm.ask("style", prompt, feature="memory", ref="style").text.strip()[:MAX_CHARS]
        except AppError as e:
            log.warning("style distill failed: %s", e.code)
            self.audit.record("system", "style.distill", "style", "fail", e.code, (time.monotonic() - t0) * 1000)
            return False
        self.st.set_setting("style.text", text)
        self.st.set_setting("style.updated", day.isoformat())
        self.audit.record("system", "style.distill", "style", "ok", None, (time.monotonic() - t0) * 1000, {"chars": len(text)})
        return True
