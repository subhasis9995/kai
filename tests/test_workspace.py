import subprocess

from kai.workspace import deleted_files, ensure_workspace, finish_task, prepare_task_branch


def test_creates_git_repo_with_initial_commit(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    assert (ws / ".git").exists()
    log = subprocess.run(["git", "-C", str(ws), "log", "--oneline"], capture_output=True, text=True).stdout
    assert log.strip()

def test_idempotent(tmp_path):
    a = ensure_workspace(tmp_path / "ws")
    (a / "f.txt").write_text("x")
    ensure_workspace(tmp_path / "ws")
    assert (a / "f.txt").exists()


# ---- PC-28/C-H6 deletion guard: `deleted_files` is the primitive `code_task`'s escalation is built on.

def test_deleted_files_lists_only_paths_missing_from_base(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    (ws / "keep.txt").write_text("keep", encoding="utf-8")
    (ws / "victim.txt").write_text("bye", encoding="utf-8")
    finish_task(ws, "seed")  # commits keep.txt/victim.txt onto master
    prepare_task_branch(ws, 1)
    (ws / "victim.txt").unlink()
    (ws / "new.txt").write_text("new", encoding="utf-8")  # a genuinely new file never counts as "deleted"
    assert deleted_files(ws) == ["victim.txt"]


def test_deleted_files_empty_when_nothing_removed(tmp_path):
    ws = ensure_workspace(tmp_path / "ws")
    prepare_task_branch(ws, 2)
    (ws / "added.txt").write_text("x", encoding="utf-8")
    assert deleted_files(ws) == []
