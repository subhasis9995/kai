"""Chat history budget (PCH-05): every chat path (reply, grounded, page, ladder, understand, loop) reads the history string the
chat engine builds, so the cap lives here, once. A long pasted report or stock review is cut head+tail per message, and the whole
history is kept under a budget by dropping the oldest window messages first (the rolling summary line always stays)."""
from __future__ import annotations

MSG_CHARS = 1200        # one message in the history window (head + tail)
HISTORY_CHARS = 6000    # the whole history string, summary included
SUMMARY_EVERY = 6       # messages that must leave the window before the rolling summary is rewritten
SUMMARY_PREFIX = "Earlier in this chat"


def clip(text: str, n: int) -> str:
    """Head and tail of `text` within about `n` characters, with a marker of what was cut."""
    text = text or ""
    if len(text) <= n:
        return text
    half = max(1, (n - 20) // 2)
    return f"{text[:half]} …[{len(text) - 2 * half} chars cut]… {text[-half:]}"


def fit_lines(lines: list[str], budget: int = HISTORY_CHARS) -> str:
    """Join history lines within `budget`: keep the summary line (first, if present) and the newest messages."""
    head = [lines[0]] if lines and lines[0].startswith(SUMMARY_PREFIX) else []
    rest = lines[len(head):]
    if head and len(head[0]) > budget // 3:
        head = [clip(head[0], budget // 3)]
    used = sum(len(x) + 1 for x in head)
    keep: list[str] = []
    for line in reversed(rest):
        if used + len(line) + 1 > budget:
            if not keep:   # the newest message alone is too long: keep it, cut
                keep.append(clip(line, max(200, budget - used - 1)))
            break
        keep.append(line)
        used += len(line) + 1
    return "\n".join(head + list(reversed(keep)))
