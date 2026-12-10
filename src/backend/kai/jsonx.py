"""JSON parsing helpers for extracting unstructured model outputs (H-D2 / PH-11 / PH-24)."""
from __future__ import annotations

import json
import re

_DEC = json.JSONDecoder(strict=False)
_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def first_json_object(text: str, predicate=None) -> dict | None:
    """Scan text for the first valid JSON object, looking in fenced blocks first then raw text."""
    src = text or ""
    m = _FENCE.search(src)
    candidates = [m.group(1), src] if m else [src]
    for s in candidates:
        for i, ch in enumerate(s):
            if ch != "{":
                continue
            try:
                d, _ = _DEC.raw_decode(s, i)
            except ValueError:
                continue
            if isinstance(d, dict):
                if predicate is None or predicate(d):
                    return d
    return None
