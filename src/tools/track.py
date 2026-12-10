"""Task tracker: edits docs/tasks/TASKS.md + PROGRESS.md.
Usage: python tools/track.py status|next|start ID|done ID|block ID "why"
"""
import re, sys, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / "docs/tasks/TASKS.md"
PROGRESS = ROOT / "docs/tasks/PROGRESS.md"
LINE = re.compile(r"^- \[(.)\] (\S+) · (.*)$")

def parse(path):
    out = {}
    for ln in Path(path).read_text(encoding="utf-8").splitlines():
        m = LINE.match(ln)
        if m:
            d = re.search(r"deps: ([^·]*)", m.group(3))
            deps = re.findall(r"[A-Z]\d*-\d+", d.group(1)) if d else []
            out[m.group(2)] = (m.group(1), deps)
    return out

def next_task(path=TASKS):
    tasks = parse(path)
    for tid, (st, deps) in tasks.items():
        if st in " ~" and all(tasks.get(d, ("x",))[0] == "x" for d in deps):
            return tid
    return None

def set_status(path, progress, tid, mark, note=""):
    path, progress = Path(path), Path(progress)
    if tid not in parse(path):
        raise KeyError(tid)
    text = re.sub(rf"^- \[.\] {re.escape(tid)} ", f"- [{mark}] {tid} ", path.read_text(encoding="utf-8"), flags=re.M)
    path.write_text(text, encoding="utf-8")
    nxt = next_task(path) or "DONE"
    word = {"x": "done", "~": "started", "!": "blocked", " ": "reset"}[mark]
    entry = f"- {datetime.date.today()} · {tid} {word}" + (f" · {note}" if note else "")
    body = re.sub(r"^NEXT: .*$", f"NEXT: {nxt}", progress.read_text(encoding="utf-8"), count=1, flags=re.M)
    progress.write_text(body.rstrip("\n") + "\n" + entry + "\n", encoding="utf-8")

def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "next":
        print(next_task() or "DONE")
    elif cmd == "status":
        t = parse(TASKS); n = sum(v[0] == "x" for v in t.values())
        print(f"{n}/{len(t)} done · next: {next_task()}")
    elif cmd in ("start", "done", "block"):
        mark = {"start": "~", "done": "x", "block": "!"}[cmd]
        set_status(TASKS, PROGRESS, argv[2], mark, argv[3] if len(argv) > 3 else "")
        print("ok")
    else:
        print(__doc__)

if __name__ == "__main__":
    main(sys.argv)
