"""C-T2: docs claims that reference nonexistent files/symbols must be caught, not silently trusted."""
from tools.verify_progress import extract_claims, resolve, verify


def test_extract_claims_only_from_done_lines():
    text = (
        "- [ ] todo line references `tools/nope.py`, ignored (not done)\n"
        "- [x] done line references `tools/verify_progress.py` and `docs/tasks/PROGRESS.md`\n"
        "- [!] blocked line references `tools/nope.py`, ignored (not done)\n"
    )
    claims = extract_claims(text)
    assert claims == ["tools/verify_progress.py", "docs/tasks/PROGRESS.md"]


def test_skip_annotated_line_is_exempt():
    text = "- [x] references `tools/does_not_exist.py` <!-- verify:skip vendored example, not ours -->\n"
    assert extract_claims(text) == []


def test_resolve_existing_file_passes():
    assert resolve("tools/verify_progress.py") is None


def test_resolve_missing_file_fails():
    reason = resolve("tools/this_file_does_not_exist_anywhere.py")
    assert reason is not None
    assert "no such file" in reason


def test_resolve_bare_filename_matches_by_suffix():
    # docs commonly write `caveman.py` meaning wherever it actually lives (src/kai/caveman.py)
    assert resolve("caveman.py") is None


def test_resolve_bare_filename_with_no_real_match_fails():
    reason = resolve("totally_made_up_module_xyz123.py")
    assert reason is not None
    assert "no such file" in reason


def test_resolve_ignores_non_path_claims():
    # bare symbols, CLI flags, prose fragments: not our business, must not false-positive
    assert resolve("ToolRegistry.register") is None
    assert resolve("--dangerously-skip-permissions") is None
    assert resolve("agent paused") is None


def test_resolve_test_node_id_checks_def_exists():
    assert resolve("tests/test_verify_progress.py::test_resolve_existing_file_passes") is None
    reason = resolve("tests/test_verify_progress.py::test_this_test_does_not_exist")
    assert reason is not None
    assert "no def/class named" in reason


def test_verify_collects_problems_from_multiple_files(tmp_path):
    good = tmp_path / "GOOD.md"
    good.write_text("- [x] fine, references `tools/verify_progress.py`\n", encoding="utf-8")
    bad = tmp_path / "BAD.md"
    bad.write_text("- [x] broken, references `nowhere/nothing.py`\n", encoding="utf-8")
    problems = verify([good, bad])
    assert len(problems) == 1
    assert problems[0][0] == bad
    assert problems[0][1] == "nowhere/nothing.py"


def test_real_docs_tree_resolves_cleanly_or_reports_exactly_what_is_wrong():
    """Not a hard assertion on zero problems (the existing docs predate this tool) - just proves the
    tool runs end-to-end over the real tree without crashing."""
    from tools.verify_progress import find_progress_files
    files = find_progress_files()
    assert files, "expected at least PROGRESS.md/TASKS.md to be found"
    verify(files)  # must not raise
