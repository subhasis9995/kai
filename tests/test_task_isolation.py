import json
import subprocess

import pytest

from kai.orchestrator import Orchestrator, needs_tools
from kai.skills import SkillLibrary
from kai.store import Store
from kai.workspace import collect_evidence, ensure_workspace, finish_task, prepare_task_branch


def git(ws, *a):
    return subprocess.run(["git", "-C", str(ws), *a], capture_output=True, text=True).stdout


def files_on(ws, branch):
    return set(git(ws, "ls-tree", "-r", "--name-only", branch).split())


def test_workspace_ignores_pycache_and_pyc(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    assert "__pycache__/" in (ws / ".gitignore").read_text()


def test_each_task_branch_starts_from_clean_master(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    prepare_task_branch(ws, 1)
    (ws / "one.py").write_text("print(1)\n")
    finish_task(ws, 1)
    prepare_task_branch(ws, 2)
    assert not (ws / "one.py").exists()          # task 1's output is not visible to task 2
    assert git(ws, "branch", "--show-current").strip() == "task/2"
    assert "one.py" in files_on(ws, "task/1")    # ...but it is preserved on its own branch


def test_leftover_uncommitted_files_are_preserved_not_lost(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    prepare_task_branch(ws, 1)
    (ws / "orphan.py").write_text("x = 1\n")     # never finished / committed
    prepare_task_branch(ws, 2)
    assert "orphan.py" in files_on(ws, "task/1")


def test_evidence_only_shows_this_tasks_changes_and_does_not_stage(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    prepare_task_branch(ws, 1)
    (ws / "old_task.py").write_text("OLD = 1\n")
    finish_task(ws, 1)
    prepare_task_branch(ws, 2)
    (ws / "blog_jev.md").write_text("# Jev\n")
    ev = collect_evidence(ws, 2)
    assert "blog_jev.md" in ev and "old_task.py" not in ev
    assert git(ws, "diff", "--cached", "--name-only").strip() == ""   # evidence must not leave things staged


def test_pycache_never_in_evidence(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    prepare_task_branch(ws, 3)
    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "x.cpython-314.pyc").write_bytes(b"\x00")
    (ws / "real.py").write_text("y = 2\n")
    ev = collect_evidence(ws, 3)
    assert "real.py" in ev and ".pyc" not in ev


@pytest.mark.parametrize("step,expected", [
    ("Save the blog to a new file blog_jev.md", True),
    ("Write hello.py and a pytest test", True),
    ("Run pytest and confirm green", True),
    ("Stage only that file with git add", True),
    ("Create the config.json file", True),
    ("Proofread and format the draft as Markdown", False),
    ("Write a short outline with a title and 3 sections", False),
    ("Summarise the result for the user", False),
])
def test_needs_tools_guard(step, expected):
    assert needs_tools(step) is expected


class Script:
    def __init__(self, **k):
        self.k, self.calls = k, []

    def __call__(self, kind, prompt):
        self.calls.append((kind, prompt))
        r = self.k[kind]
        return r.pop(0) if isinstance(r, list) else r


REFL = json.dumps({"lesson": None, "skill": None, "draft": None})


def test_soft_step_that_touches_files_is_forced_heavy(tmp_path):
    plan = json.dumps([{"step": "Save the post to blog.md", "weight": "soft"},
                       {"step": "Proofread the draft", "weight": "soft"}])
    llm = Script(plan=plan, review="PASS", summary="s", reflect=REFL)
    heavy, soft = [], []
    st = Store(tmp_path / "k.db")
    o = Orchestrator(st, SkillLibrary(tmp_path), llm, lambda t, s, c: heavy.append(s) or "h", lambda *a: None,
                     root=tmp_path, soft_executor=lambda t, s, c: soft.append(s) or "s")
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert heavy == ["Save the post to blog.md"] and soft == ["Proofread the draft"]
    routes = [r["action"] for r in st.get_trace(tid) if (r["action"] or "").startswith("route:")]
    assert routes[0].startswith("route:heavy:")


def test_on_start_and_on_finish_hooks(tmp_path):
    events = []
    llm = Script(plan='[{"step":"a","weight":"heavy"}]', review="PASS", summary="s", reflect=REFL)
    st = Store(tmp_path / "k.db")
    o = Orchestrator(st, SkillLibrary(tmp_path), llm, lambda *a: "o", lambda *a: None, root=tmp_path,
                     on_start=lambda tid: events.append(("start", tid)), on_finish=lambda tid: events.append(("finish", tid)))
    tid = st.create_task("cli", "me", "x")
    o.run(tid)
    assert events == [("start", tid), ("finish", tid)]


def test_on_finish_also_called_on_failure(tmp_path):
    events = []
    llm = Script(plan='[{"step":"a","weight":"heavy"}]', review="FIX: nope", summary="s", reflect=REFL)
    st = Store(tmp_path / "k.db")
    o = Orchestrator(st, SkillLibrary(tmp_path), llm, lambda *a: "o", lambda *a: None, root=tmp_path, max_fix=1,
                     on_start=lambda tid: events.append("start"), on_finish=lambda tid: events.append("finish"))
    o.run(st.create_task("cli", "me", "x"))
    assert events == ["start", "finish"]


def test_on_start_not_repeated_on_resume(tmp_path):
    events = []
    llm = Script(plan='[{"step":"a","weight":"heavy"},{"step":"b","weight":"heavy"}]', review="PASS", summary="s", reflect=REFL)
    st = Store(tmp_path / "k.db")
    calls = {"n": 0}

    def exe(tid, step, ctx):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return "o"

    o = Orchestrator(st, SkillLibrary(tmp_path), llm, exe, lambda *a: None, root=tmp_path,
                     on_start=lambda tid: events.append("start"), on_finish=lambda tid: events.append("finish"))
    tid = st.create_task("cli", "me", "x")
    with pytest.raises(KeyboardInterrupt):
        o.run(tid)
    o.run(tid)
    assert events == ["start", "finish"]
