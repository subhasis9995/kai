"""PV-26 replay guard: run the presenter (rules step) over every assistant message in a database copy, read-only.

Usage: .venv\\Scripts\\python tools\\replay_answer_view.py [path/to/kai.db]
Fails (exit 1) if any message raises, leaves a raw URL in the shown text, or yields an invalid view."""
import collections
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src" / "backend"))
from kai import presenter  # noqa: E402
from kai.answer_view import validate_view  # noqa: E402

URL = re.compile(r"https?://")


def shown_text(content: str, view: dict | None) -> str:
    """What the bubble shows as text: block strings (minus link targets), or the content itself."""
    if not view:
        return content
    return " ".join(presenter._strings(view["blocks"]))


def main(db: str) -> int:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)   # noqa: TID251 - one-shot read-only CLI, no event loop
    rows = c.execute("select id, kind, content, meta, session from chat_message where role='assistant' order by id").fetchall()
    users = {}
    for sid, mid, text in c.execute("select session, id, content from chat_message where role='user' order by id"):
        users.setdefault(sid, []).append((mid, text))
    shapes, bad = collections.Counter(), []
    for mid, kind, content, meta, sid in rows:
        meta = json.loads(meta) if meta else {}
        q = ([t for i, t in users.get(sid, []) if i < mid] or [""])[-1]
        try:
            clean, out = presenter.present(content or "", meta, kind, q)
        except Exception as e:  # noqa: BLE001
            bad.append((mid, f"raised {e!r}"))
            continue
        shape = presenter.pick_shape(clean, out, kind, q)
        shapes[shape] += 1
        view = out.get("view")
        if view and validate_view(view["blocks"]) is None:
            bad.append((mid, "invalid view"))
        # markdown blocks may still hold a [text](url) link: only the link text is shown
        txt = re.sub(r"\]\(https?://[^)]+\)", "]", shown_text(clean, view))
        if kind in ("text", "search") and URL.search(txt) and shape != "status":
            bad.append((mid, "raw URL shown: " + URL.search(txt).string[max(0, URL.search(txt).start() - 40):URL.search(txt).start() + 60]))
    print(f"{len(rows)} assistant messages; shapes {dict(shapes)}; problems {len(bad)}")
    for mid, why in bad[:30]:
        print(f"  #{mid}: {why}".encode("ascii", "replace").decode())
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ".kai/data/kai.db"))
