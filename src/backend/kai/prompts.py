"""Prompts live in prompts/*.md (A-X9): one loader, {placeholders}, no prompt strings scattered in code."""
import re

from . import caveman as _caveman
from .paths import prompts_dir

DIR = prompts_dir()
_load_cache: dict[tuple[str, bool], tuple[float, str]] = {}  # (name, caveman-on) -> (mtime read at, loaded+compressed text)


def names() -> list[str]:
    return sorted(p.stem for p in DIR.glob("*.md"))


def load(name: str, caveman: bool | None = None) -> str:
    """Prompt text. Internal (agent/model-facing) prompts are caveman-compressed; prompts whose output the user reads are not.
    `caveman=True/False` forces it (tests, debugging); None follows the global switch.

    Cached by (name, resolved caveman flag) and invalidated on the file's mtime: this runs on every LLM call, so a
    static prompt is read from disk and caveman-compressed once, not on every turn."""
    p = DIR / f"{name}.md"
    if not p.exists():
        raise KeyError(f"prompt not found: {name}")
    on = _caveman.ENABLED if caveman is None else caveman
    key = (name, on)
    mtime = p.stat().st_mtime
    cached = _load_cache.get(key)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    text = p.read_text(encoding="utf-8").strip()
    result = _caveman.compress(text) if on and name not in _caveman.USER_FACING else text
    _load_cache[key] = (mtime, result)
    return result


def render(template: str, **vars) -> str:
    """Substitute {name} placeholders that were supplied; JSON braces and unknown names are left alone."""
    return re.sub(r"\{(\w+)\}", lambda m: str(vars[m.group(1)]) if m.group(1) in vars else m.group(0), template)


def get(name: str, **vars) -> str:
    t = load(name)
    return render(t, **vars) if vars else t
