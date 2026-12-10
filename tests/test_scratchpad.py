"""Scratchpads: confinement, ids, seeding, content-hash changes, cleanup (RT-07, PRT-09, PRF-42)."""
import os
import time

import pytest

from kai.paths import state_dir
from kai.scratchpad import Scratchpad, cleanup_scratchpads, scratch_root

pytestmark = pytest.mark.fast


def test_scratchpad_path_confinement(tmp_path):
    scratch = Scratchpad("run_100", "task_1", root=tmp_path)
    assert scratch.scratch_dir.exists()
    p = scratch.write_file("sub/module.py", "print('hello')")
    assert p.exists() and scratch.read_file("sub/module.py") == "print('hello')"
    with pytest.raises(ValueError, match="outside scratchpad"):
        scratch.resolve_path("../../escape.txt")


@pytest.mark.parametrize("bad", ["..", "../x", "a/b", "a\\b", "", ".hidden", "x..y", "a b"])
def test_ids_are_validated(tmp_path, bad):
    with pytest.raises(ValueError):
        Scratchpad(bad, "t", root=tmp_path)
    with pytest.raises(ValueError):
        Scratchpad("r", bad, root=tmp_path)


def test_one_root_shared_with_cleanup(tmp_path):
    assert scratch_root(tmp_path) == state_dir(tmp_path) / "data" / "scratch"
    pad = Scratchpad("r1", "t1", root=scratch_root(tmp_path))
    assert pad.scratch_dir == (scratch_root(tmp_path) / "r1" / "t1").resolve()


def test_scratchpad_export_diff_unseeded(tmp_path):
    baseline = tmp_path / "workspace"
    baseline.mkdir()
    (baseline / "existing.py").write_text("def foo():\n    return 1\n", encoding="utf-8")
    scratch = Scratchpad("run_100", "task_2", root=tmp_path / "scratch")
    scratch.write_file("existing.py", "def foo():\n    return 2\n")
    scratch.write_file("new_file.txt", "line A\nline B\n")
    diff = scratch.export_diff(baseline_dir=baseline)
    assert "-    return 1" in diff and "+    return 2" in diff
    assert "new_file.txt" in diff and "+line A" in diff
    assert (baseline / "existing.py").read_text(encoding="utf-8") == "def foo():\n    return 1\n"
    assert not (baseline / "new_file.txt").exists()


def test_seeded_changes_by_content_and_deletions(tmp_path):
    baseline = tmp_path / "ws"
    (baseline / ".git").mkdir(parents=True)
    (baseline / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    (baseline / "keep.py").write_text("k = 1\n", encoding="utf-8")
    (baseline / "same.py").write_text("s = 1\n", encoding="utf-8")
    (baseline / "gone.py").write_text("g = 1\n", encoding="utf-8")
    pad = Scratchpad("run_s", "t", root=tmp_path / "scratch")
    assert pad.seed(baseline) == 3                                  # .git skipped
    assert pad.read_file("keep.py") == "k = 1\n"
    pad.write_file("keep.py", "k = 2\n")
    pad.write_file("same.py", "s = 1\n")                            # rewritten with the same bytes: not a change
    pad.delete_file("gone.py")
    pad.write_file("added.py", "a = 1\n")
    ch = pad.changes()
    assert set(ch) == {"keep.py", "gone.py", "added.py"} and ch["gone.py"] is None
    diff = pad.export_diff()
    assert "+k = 2" in diff and "-g = 1" in diff and "+++ /dev/null" in diff and "+a = 1" in diff
    assert "same.py" not in diff


def test_seed_refuses_a_huge_baseline(tmp_path):
    baseline = tmp_path / "ws"
    baseline.mkdir()
    (baseline / "big.txt").write_text("x" * 100, encoding="utf-8")
    pad = Scratchpad("run_b", "t", root=tmp_path / "scratch")
    with pytest.raises(ValueError):
        pad.seed(baseline, max_bytes=10)
    assert pad.files() == set()


def test_cleanup_uses_the_newest_mtime_inside_the_run(tmp_path):
    root = tmp_path / "scratch"
    old = Scratchpad("run_old", "task_old", root=root)
    old.write_file("old.txt", "old content")
    busy = Scratchpad("run_busy", "task", root=root)
    busy.write_file("fresh.txt", "still being written")
    Scratchpad("run_new", "task_new", root=root).write_file("new.txt", "new")

    ten_days = time.time() - 10 * 86400
    for p in [root / "run_old", *(root / "run_old").rglob("*")]:
        os.utime(p, (ten_days, ten_days))
    os.utime(root / "run_busy", (ten_days, ten_days))               # only the folder is old: a file inside is fresh

    assert cleanup_scratchpads(root=root, max_age_days=7) == 1
    assert not (root / "run_old").exists()
    assert (root / "run_busy").exists() and (root / "run_new").exists()


def test_services_cleanup_call_hits_the_scratchpad_root(tmp_path):
    """`services.runtime_cleanup` calls `cleanup_scratchpads(base_dir=cfg.home)`: same folder Scratchpad uses."""
    pad = Scratchpad("run_old", "t", root=scratch_root(tmp_path))
    pad.write_file("f.txt", "x")
    ten_days = time.time() - 10 * 86400
    run_dir = scratch_root(tmp_path) / "run_old"
    for p in [run_dir, *run_dir.rglob("*")]:
        os.utime(p, (ten_days, ten_days))
    assert cleanup_scratchpads(base_dir=tmp_path, max_age_days=7) == 1
    assert not run_dir.exists()

