"""Golden routing set (PO-01, SPEC-onebrain OB-3): does a request reach the right capability, whether typed as a slash command or
in plain words (English or Bengali)?

`tests/golden/routing.jsonl` rows: {id, text, lang: en|bn, form: plain|slash, expect: [capability, ...]}; any name in `expect` is
a correct pick, the first is the preferred one. `score(select, rows, k)` runs a selector - `select(text) -> [capability, ...]`
ranked best first - and reports top-1 and top-k hit rates overall and per form/language, plus the misses.

Pass bar for the selector (PO-13): top-k >= 0.95 and top-1 >= 0.85."""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

GOLDEN = Path(__file__).resolve().parents[4] / "tests" / "golden" / "routing.jsonl"
TOP_K = 12
PASS_TOP1, PASS_TOPK = 0.85, 0.95

# Capabilities that are not a single registry tool: a plain model reply, a task-status answer from the DB, and the agents that
# run as durable sub-runs (SPEC-onebrain OB-3/OB-4). The catalog (PO-10) defines them; until then the golden set may name them.
PSEUDO = frozenset({"reply", "task_status", "browser_run", "desktop_run"})


def load(path: Path | str = GOLDEN) -> list[dict]:
    return [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]


def _rate(hits: int, n: int) -> float:
    return round(hits / n, 3) if n else 0.0


def score(select: Callable[[str], list[str]], rows: list[dict], k: int = TOP_K) -> dict:
    groups: dict[str, list[int]] = {}
    misses = []
    for r in rows:
        try:
            got = list(select(r["text"]) or [])
        except Exception as e:  # noqa: BLE001 - a crashing selector is a miss, not a crash of the eval
            got = [f"error:{type(e).__name__}"]
        top1 = bool(got) and got[0] in r["expect"]
        topk = any(g in r["expect"] for g in got[:k])
        for g in ("all", f"form:{r['form']}", f"lang:{r['lang']}"):
            h = groups.setdefault(g, [0, 0, 0])
            h[0] += 1
            h[1] += top1
            h[2] += topk
        if not top1:
            misses.append({"id": r["id"], "text": r["text"], "expect": r["expect"], "got": got[:3]})
    out = {g: {"n": n, "top1": _rate(t1, n), "topk": _rate(tk, n)} for g, (n, t1, tk) in groups.items()}
    out["misses"] = misses
    out["passed"] = out.get("all", {}).get("top1", 0) >= PASS_TOP1 and out.get("all", {}).get("topk", 0) >= PASS_TOPK
    return out


# ---------------------------------------------------------------- baseline: today's deterministic routing (before PO-13)
# `_chat_routing._dispatch` routes only slash commands deterministically; plain words go to the model with ~101 tool lines and no
# test that it picks the right one. This baseline records that: a slash command maps to its capability, plain words map to nothing.
SLASH = {"research": "deep_research", "stock": "stock_analysis", "study": "study_course", "mail": "mail_search", "agenda": "cal_list", "browse": "browser_run", "search": "web_search",
         "thread": "thread_capture", "task": "code_task", "build": "build_app", "pc": "host_shell"}
_SLASH = re.compile(r"^/(\w+)")


def slash_baseline(text: str) -> list[str]:
    m = _SLASH.match(text.strip())
    cap = SLASH.get(m.group(1).lower()) if m else None
    return [cap] if cap else []
