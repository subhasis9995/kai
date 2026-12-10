"""Runtime state (db, logs, models, documents, workspace, inbox, lessons) lives in one hidden folder, `.kai/`,
inside a source checkout. A relocated or packaged app (KAI_HOME / frozen) keeps it flat in its own home."""
import sys

from kai import paths
from kai.config import Config


def test_state_dir_is_dot_kai_in_the_source_checkout():
    root = paths.resource_root()
    assert paths.state_dir(root) == root / ".kai"
    assert Config().state == root / ".kai"
    assert Config().workspace == root / ".kai" / "workspace"


def test_state_dir_is_the_home_itself_for_a_relocated_app(tmp_path):
    assert paths.state_dir(tmp_path) == tmp_path
    assert Config(home=tmp_path).workspace == tmp_path / "workspace"


def test_state_dir_is_the_home_when_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert paths.state_dir(tmp_path) == tmp_path


def test_migrate_moves_legacy_folders_once_and_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "resource_root", lambda: tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "kai.db").write_text("db", encoding="utf-8")
    (tmp_path / "models").mkdir()
    (tmp_path / "inbox" / "docs").mkdir(parents=True)
    (tmp_path / "skills").mkdir()                       # shipped defaults stay where they are
    (tmp_path / ".kai" / "lessons").mkdir(parents=True)  # already migrated: left alone
    (tmp_path / "lessons").mkdir()
    (tmp_path / "lessons" / "task-1.md").write_text("old", encoding="utf-8")
    moved = paths.migrate_legacy(tmp_path)
    assert sorted(moved) == ["data", "inbox", "models"]
    assert (tmp_path / ".kai" / "data" / "kai.db").read_text(encoding="utf-8") == "db"
    assert not (tmp_path / "data").exists() and (tmp_path / "skills").is_dir()
    assert (tmp_path / "lessons" / "task-1.md").exists()  # target existed -> no clobber
    assert paths.migrate_legacy(tmp_path) == []


def test_migrate_is_a_noop_outside_the_checkout(tmp_path):
    (tmp_path / "data").mkdir()
    assert paths.migrate_legacy(tmp_path) == []
    assert (tmp_path / "data").is_dir()


def test_seed_home_makes_state_folders_under_state_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "resource_root", lambda: tmp_path)
    paths.seed_home(tmp_path)
    assert all((tmp_path / ".kai" / d).is_dir() for d in ("data", "lessons", "models"))
    assert (tmp_path / "skills").is_dir()


def test_migrate_handles_read_only_files(tmp_path, monkeypatch):
    import os
    import stat
    monkeypatch.setattr(paths, "resource_root", lambda: tmp_path)
    f = tmp_path / "workspace" / ".git" / "objects" / "ab" / "cd"
    f.parent.mkdir(parents=True)
    f.write_text("x", encoding="utf-8")
    os.chmod(f, stat.S_IREAD)
    monkeypatch.setattr(os, "rename", lambda *a: (_ for _ in ()).throw(PermissionError("locked")))
    assert paths.migrate_legacy(tmp_path) == ["workspace"]
    assert (tmp_path / ".kai" / "workspace" / ".git" / "objects" / "ab" / "cd").read_text(encoding="utf-8") == "x"
    assert not (tmp_path / "workspace").exists()
