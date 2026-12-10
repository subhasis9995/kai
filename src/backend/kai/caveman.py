"""Caveman compression for INTERNAL prompts (P45-03).

Agent-to-model instructions carry no politeness: articles, filler, pleasantries and hedges cost tokens on every
call and add nothing. Rules follow the caveman skill: drop articles/filler/hedging, keep code, numbers, negations and
constraints ("never", "only", "must", "except") exactly. Only free text is touched; code, JSON shapes,
{placeholders}, URLs, quoted strings and <<<...>>> blocks pass through byte for byte.

Prompts that produce text the USER reads keep their normal style, so replies to the user are not terse by accident."""
import os
import re

ENABLED = os.environ.get("KAI_CAVEMAN", "1") != "0"

# Prompts whose OUTPUT is prose for the user: leave their instructions (and therefore the reply style) alone.
USER_FACING = frozenset({
    "chat", "answer", "web_answer", "brief", "ai_digest", "top5", "summary", "thought", "expert", "task_qa",
    "style_trip", "idea", "claude.summary", "dream_counterfactual", "story", "claude.stock_review", "stock_review", "present", "synthesize",
    "study.lesson", "study.curriculum", "study.quiz", "study.ask", "study.variant", "study.glossary",
    "blog.writer", "blog.editor", "research.ask", "research.section", "research.summary",
    # PSK: schema-heavy prompts whose output is parsed as JSON and whose rules must stay exactly as written (skills become trusted text)
    "skill_author", "skill_review", "claude.skill_author", "claude.skill_review",
})

_FENCE = re.compile(r"```.*?```", re.S)
_INLINE = re.compile(r"`[^`\n]*`|<<<.*?>>>|https?://\S+|\"[^\"\n]{0,120}\"|<[^<>\n]{1,40}>", re.S)
_NUM = re.compile(r"\d+(?:[.,]\d+)*%?")
_PHRASES = [
    (r"\bplease note that\b", ""), (r"\bnote that\b", ""), (r"\bin order to\b", "to"), (r"\bdue to the fact that\b", "because"),
    (r"\bmake sure (?:that )?(?:you )?(?:to )?", ""), (r"\bit is important (?:that you |to )", ""), (r"\bfeel free to\b", ""),
    (r"\byou (?:will )?(?:need|have) to\b", ""), (r"\byou (?:should|are going to|will)\b", ""), (r"\b(?:is|are|be) able to\b", "can"),
    (r"\bat this point in time\b", "now"), (r"\ba lot of\b", "many"), (r"\bof course,?\s*", ""), (r"\bI think\b", ""),
    (r"\btry to\b", ""), (r"\bmight want to\b", ""), (r"\bas (?:much|far) as possible\b", "max"),
]
_FILLER = re.compile(r"\b(?:just|really|basically|actually|simply|very|quite|please|kindly|certainly|obviously|definitely|essentially|perhaps|maybe)\b[ \t]*", re.I)
_ARTICLE = re.compile(r"(?<![\w/.\-])(?:a|an|the)[ \t]+(?=[A-Za-z(\"'])", re.I)
_BULLET = re.compile(r"^(\s*(?:[-*>]\s+|\d+[.)]\s+)?)(.*)$")


def _balanced_braces(text: str) -> list[tuple[int, int]]:
    """Spans of {...} groups that look like JSON shapes or placeholders (balanced, containing a quote, colon, dots or a bare word)."""
    spans, i, n = [], 0, len(text)
    while i < n:
        if text[i] == "{":
            depth, j = 0, i
            while j < n:
                depth += text[j] == "{"
                depth -= text[j] == "}"
                j += 1
                if depth == 0:
                    break
            if depth == 0:
                spans.append((i, j))
                i = j
                continue
        i += 1
    return spans


def _protected(text: str) -> list[tuple[int, int]]:
    spans = _balanced_braces(text)
    spans += [m.span() for m in _INLINE.finditer(text)] + [m.span() for m in _NUM.finditer(text)]
    spans.sort()
    merged: list[list[int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def _squeeze(seg: str) -> str:
    for pat, rep in _PHRASES:
        seg = re.sub(pat, rep, seg, flags=re.I)
    seg = _FILLER.sub("", seg)
    seg = _ARTICLE.sub("", seg)
    return seg


def _line(line: str) -> str:
    m = _BULLET.match(line)
    prefix, body = m.group(1), m.group(2)
    if not body.strip():
        return line
    out, pos = [], 0
    for a, b in _protected(body):
        out.append(_squeeze(body[pos:a]))
        out.append(body[a:b])
        pos = b
    out.append(_squeeze(body[pos:]))
    text = "".join(out)
    text = re.sub(r"(?<=\S)[ \t]{2,}", " ", text)          # collapse gaps left by removals (never inside protected text: it has no removals)
    text = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
    return prefix + text.strip(" \t") if text.strip() else ""


def compress(text: str) -> str:
    if not text:
        return text
    parts, pos = [], 0
    for m in _FENCE.finditer(text):
        parts.append("\n".join(_line(x) for x in text[pos:m.start()].split("\n")))
        parts.append(m.group(0))
        pos = m.end()
    parts.append("\n".join(_line(x) for x in text[pos:].split("\n")))
    return "".join(parts)
