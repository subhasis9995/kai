"""Per-turn context a tool can read without being handed it: which chat the current turn belongs to (set in `_chat_routing._execute`)."""
from __future__ import annotations

import contextvars

current_session: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_session", default=None)
