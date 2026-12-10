"""Engineering standards for built apps (SPEC-build BD-S1..S4): rules in every prompt and in the project, a deterministic check, a bounded fix loop."""
from __future__ import annotations

import pytest
from tests.test_build_service import VERIFY, env, go  # noqa: F401

from kai.build import prompts, standards
from kai.build.bootstrap import write_rules

GOOD_README = """# Todo

## Overview
A small command line todo tool that keeps tasks in a local JSON file so you can add, list and finish them.

## Setup
Install Python 3.12, then run `uv sync`. Copy `.env.example` to `.env` and set `TODO_FILE`.

## Configuration
`TODO_FILE` is the path of the JSON file.

## Usage
Run `uv run python -m todo add "buy milk"`.

## Tests
Run `uv run pytest`.
"""


def put(root, rel, text=""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf8")


def rules(found):
    return sorted({f["rule"] for f in found})


def python_app(root, readme=GOOD_README):
    put(root, "README.md", readme)
    put(root, "pyproject.toml", "[project]\nname='todo'\n")
    put(root, ".gitignore", ".venv/\n.env\n__pycache__/\n")
    put(root, ".env.example", "TODO_FILE=todo.json\n")
    put(root, "src/todo/__init__.py", '"""Todo."""\n')
    put(root, "src/todo/core.py", '"""Task storage."""\nimport os\n\n\ndef path():\n    """Where tasks live."""\n    return os.environ.get("TODO_FILE", "todo.json")\n')
    put(root, "tests/test_core.py", "def test_x():\n    assert 1\n")


def test_a_well_formed_python_project_has_no_findings(tmp_path):
    python_app(tmp_path)
    assert standards.check(tmp_path) == []


def test_an_empty_or_missing_folder_has_nothing_to_check(tmp_path):
    assert standards.check(tmp_path) == [] and standards.check(tmp_path / "nope") == []


def test_large_source_files_are_flagged_but_not_generated_or_vendored_ones(tmp_path):
    python_app(tmp_path)
    put(tmp_path, "src/todo/big.py", '"""Big."""\n' + "x = 1\n" * 400)
    put(tmp_path, "node_modules/x/index.js", "a\n" * 900)
    put(tmp_path, "src/todo/data.min.js", "a\n" * 900)
    f = standards.check(tmp_path)
    assert rules(f) == ["file-size"] and f[0]["path"].replace("\\", "/") == "src/todo/big.py"


def test_readme_must_exist_and_have_the_sections_a_newcomer_needs(tmp_path):
    python_app(tmp_path, readme="# Todo\nA tool.\n")
    f = standards.check(tmp_path)
    assert "readme" in rules(f) and any("Setup" in x["message"] for x in f) and any("Usage" in x["message"] for x in f)
    (tmp_path / "README.md").unlink()
    assert any("missing" in x["message"] for x in standards.check(tmp_path) if x["rule"] == "readme")


def test_env_use_needs_env_example_and_a_gitignored_env_and_no_hardcoded_secrets(tmp_path):
    python_app(tmp_path)
    (tmp_path / ".env.example").unlink()
    put(tmp_path, ".gitignore", ".venv/\n")
    put(tmp_path, ".env", "TODO_FILE=x\n")
    put(tmp_path, "src/todo/api.py", '"""Api."""\nAPI_KEY = "sk-live-1234567890abcdef"\n')
    found = rules(standards.check(tmp_path))
    assert found == ["env", "secrets"]


def test_each_stack_needs_its_build_file_and_gitignore(tmp_path):
    put(tmp_path, "README.md", GOOD_README.replace(".env.example", "the settings"))
    put(tmp_path, "src/main/java/App.java", "/** Entry point. */\npublic class App {\n}\n")
    f = standards.check(tmp_path)
    assert {"stack", "gitignore"} <= set(rules(f)) and any("pom.xml" in x["message"] for x in f)
    put(tmp_path, "pom.xml", "<project/>")
    put(tmp_path, ".gitignore", "target/\n")
    assert "stack" not in rules(standards.check(tmp_path))


def test_python_public_code_needs_docstrings(tmp_path):
    python_app(tmp_path)
    put(tmp_path, "src/todo/cli.py", "import sys\n\n\ndef main():\n    return 0\n\n\nclass Runner:\n    pass\n")
    f = [x for x in standards.check(tmp_path) if x["rule"] == "docs"]
    assert f and "module" in f[0]["message"].lower() or any("main" in x["message"] for x in f)


def test_the_report_lists_findings_or_says_all_clear(tmp_path):
    assert "meets" in standards.render_report([]).lower()
    txt = standards.render_report([{"rule": "readme", "path": "README.md", "message": "README.md is missing"}])
    assert "README.md is missing" in txt and "readme" in txt


def test_rules_go_into_every_prompt_and_into_the_project(tmp_path):
    assert "300 lines" in prompts.PREAMBLE and ".env" in prompts.PREAMBLE and "README" in prompts.PREAMBLE
    assert "README" in prompts.render("stories", idea="x") and ".env" in prompts.render("architecture", idea="x")
    assert "Fix every one" in prompts.render("standards", findings="- a")
    write_rules(tmp_path)
    first = (tmp_path / "CLAUDE.md").read_text(encoding="utf8")
    assert standards.START in first and "300 lines" in first
    put(tmp_path, "CLAUDE.md", "# Mine\n\nKeep this.\n" + first)
    write_rules(tmp_path)
    again = (tmp_path / "CLAUDE.md").read_text(encoding="utf8")
    assert again.count(standards.START) == 1 and "Keep this." in again


async def test_verify_fixes_findings_in_a_bounded_loop_and_reports_what_is_left(env, tmp_path):  # noqa: F811
    svc, fake, tree, boot, st = env
    svc.set_gates([])
    put(tmp_path, "app.py", '"""App."""\n' + "x = 1\n" * 400)
    jid = await svc.start("A tiny todo command line tool", str(tmp_path), session="s1")
    j = await svc.wait(jid)
    assert j["status"] == "done"
    assert fake.phases().count("standards") == 2                              # two fix rounds, then it stops asking
    assert fake.phases()[-5:] == ["standards", "standards", *VERIFY]
    report = (tmp_path / "_bmad-output/verification/standards.md").read_text(encoding="utf8")
    assert "file-size" in report or "app.py" in report
    assert j["flags"]["standards"]["open"] >= 1 and j["flags"]["standards"]["rounds"] == 2


async def test_a_clean_project_costs_no_fix_run(env, tmp_path):  # noqa: F811
    svc, fake, tree, boot, st = env
    svc.set_gates([])
    python_app(tmp_path)
    jid = await svc.start("A tiny todo command line tool", str(tmp_path), session="s1")
    j = await svc.wait(jid)
    assert "standards" not in fake.phases() and j["flags"]["standards"] == {"open": 0, "rounds": 0}


@pytest.mark.parametrize("name", ["brief", "prd", "ux", "architecture", "stories", "build", "review", "tests", "retro", "fix"])
def test_every_run_prompt_carries_the_rules(name):
    assert "300 lines" in prompts.render(name, idea="x", ref="1.1", feedback="f")
