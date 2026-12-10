"""Plain /task work is held to the same engineering standards as the BMAD build (kai.task_standards)."""
from __future__ import annotations

import subprocess

from kai import task_standards as ts
from kai.workspace import ensure_workspace, prepare_task_branch


def put(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf8")


async def test_a_clean_folder_costs_no_fix_run_and_is_noted(tmp_path):
    notes, runs = [], []

    async def run(p):
        runs.append(p)
    found = await ts.enforce(run, lambda a, o: notes.append((a, o)), str(tmp_path))
    assert found == [] and runs == [] and notes[-1][0] == "standards check" and "meets" in notes[-1][1]


async def test_findings_get_bounded_fix_runs_then_are_reported(tmp_path):
    put(tmp_path, "app.py", '"""App."""\n' + "x = 1\n" * 400)
    notes, runs = [], []

    async def run(p):
        runs.append(p)
    found = await ts.enforce(run, lambda a, o: notes.append((a, o)), str(tmp_path))
    assert len(runs) == ts.ROUNDS and found and "app.py" in runs[0] and "<findings>" in runs[0]
    assert [a for a, _ in notes].count("standards check") == 1 and "app.py" in notes[-1][1]


async def test_a_fix_that_works_stops_the_loop(tmp_path):
    put(tmp_path, "app.py", '"""App."""\n' + "x = 1\n" * 400)
    runs = []

    async def run(p):
        runs.append(p)
        put(tmp_path, "app.py", '"""App."""\nx = 1\n')
        put(tmp_path, "README.md", "# App\n\n## Overview\n" + "A tiny app. " * 30 + "\n\n## Setup\nInstall Python.\n\n## Usage\nRun it.\n")
        put(tmp_path, "pyproject.toml", "[project]\nname='app'\n")
        put(tmp_path, ".gitignore", ".venv/\n")
    found = await ts.enforce(run, lambda a, o: None, str(tmp_path))
    assert len(runs) == 1 and found == []


async def test_a_failing_fix_run_is_noted_and_never_raises(tmp_path):
    put(tmp_path, "app.py", '"""App."""\n' + "x = 1\n" * 400)
    notes = []

    async def run(p):
        raise RuntimeError("claude exited 1")
    found = await ts.enforce(run, lambda a, o: notes.append(a), str(tmp_path))
    assert found and "standards fix failed" in notes


def test_a_task_folder_gets_the_rules_in_its_claude_md(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    prepare_task_branch(ws, 7)
    text = (ws / "CLAUDE.md").read_text(encoding="utf8")
    assert "300 lines" in text and ".env.example" in text and "README" in text
    prepare_task_branch(ws, 8)
    assert (ws / "CLAUDE.md").read_text(encoding="utf8").count("kai-build-standards:start") == 1
    assert subprocess.run(["git", "branch", "--show-current"], cwd=ws, capture_output=True, text=True).stdout.strip() == "task/8"  # noqa: S603,S607
