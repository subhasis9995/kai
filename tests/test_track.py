import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src" / "tools"))
import track

TASKS = "- [ ] A-1 · one · deps: –\n- [ ] A-2 · two · deps: A-1\n- [ ] A-3 · three · deps: –\n"

def setup(tmp_path):
    t = tmp_path / "TASKS.md"; p = tmp_path / "PROGRESS.md"
    t.write_text(TASKS, encoding="utf-8"); p.write_text("NEXT: A-1\n\n## Log\n")
    return t, p

def test_next_respects_deps(tmp_path):
    t, p = setup(tmp_path)
    assert track.next_task(t) == "A-1"
    track.set_status(t, p, "A-1", "x")
    assert track.next_task(t) == "A-2"

def test_start_done_block_and_log(tmp_path):
    t, p = setup(tmp_path)
    track.set_status(t, p, "A-1", "~")
    assert "- [~] A-1" in t.read_text(encoding="utf-8")
    track.set_status(t, p, "A-1", "x")
    track.set_status(t, p, "A-2", "!", "why")
    assert "- [!] A-2" in t.read_text(encoding="utf-8")
    log = p.read_text(encoding="utf-8")
    assert "A-1" in log and "why" in log and log.startswith("NEXT: A-3")

def test_unknown_id(tmp_path):
    t, p = setup(tmp_path)
    try: track.set_status(t, p, "Z-9", "x")
    except KeyError: return
    assert False
