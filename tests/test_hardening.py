import subprocess
import sys
import textwrap

import pytest

from kai.store import BudgetExceeded, Store

CHILD = textwrap.dedent('''
    import os, sys, json
    from pathlib import Path
    from kai.store import Store
    from kai.skills import SkillLibrary
    from kai.orchestrator import Orchestrator
    root = Path(sys.argv[1]); crash = sys.argv[2] == "crash"
    st = Store(root / "k.db")
    if not st.get_task(1):
        st.create_task("cli", "me", "soak")
    def llm(kind, p):
        return {"plan": "1. a\\n2. b\\n3. c", "review": "PASS", "summary": "ok", "reflect": "{}"}[kind]
    def exe(tid, step, ctx):
        with open(root / "effects.log", "a") as f:
            f.write(step + "\\n")
        if crash and step == "b":
            os._exit(9)          # hard kill: no cleanup, no exception
        return "o"
    Orchestrator(st, SkillLibrary(root), llm, exe, lambda *a: None, root=root).resume_all()
    o = Orchestrator(st, SkillLibrary(root), llm, exe, lambda *a: None, root=root)
    o.run(1)
''')


def test_hard_kill_then_resume_no_duplicate_side_effects(tmp_path):
    script = tmp_path / "child.py"
    script.write_text(CHILD, encoding="utf-8")
    r1 = subprocess.run([sys.executable, str(script), str(tmp_path), "crash"], capture_output=True, text=True)
    assert r1.returncode == 9
    st = Store(tmp_path / "k.db")
    assert st.get_task(1)["status"] == "Running"
    r2 = subprocess.run([sys.executable, str(script), str(tmp_path), "ok"], capture_output=True, text=True)
    assert r2.returncode == 0, r2.stderr
    assert st.get_task(1)["status"] == "Done"
    # step a ran once; b ran twice (was interrupted before checkpoint); c once
    assert (tmp_path / "effects.log").read_text().split() == ["a", "b", "b", "c"]


def test_monthly_budget(tmp_path):
    st = Store(tmp_path / "k.db")
    a = st.create_task("cli", "me", "a")
    b = st.create_task("cli", "me", "b")
    st.add_tokens(a, 600)
    st.add_tokens(b, 500)
    assert st.month_tokens() == 1100
    st.check_monthly_budget(2000)
    with pytest.raises(BudgetExceeded):
        st.check_monthly_budget(1000)
