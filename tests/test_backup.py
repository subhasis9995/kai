"""Backup, export, restore, retention, and delete-everything tests (A-OP1)."""
import io
import time
import zipfile

import pytest

from kai.backup import (
    apply_retention_policy,
    delete_everything,
    export_backup,
    restore_backup,
)
from kai.errors import Validation
from kai.store import Store


def test_backup_unencrypted_roundtrip(tmp_path):
    source_home = tmp_path / "source_home"
    (source_home / "data").mkdir(parents=True)
    (source_home / "documents").mkdir(parents=True)
    (source_home / "workspace").mkdir(parents=True)

    (source_home / "data" / "settings.json").write_text('{"theme": "dark"}', encoding="utf-8")
    (source_home / "documents" / "contract.txt").write_text("Confidential NDA", encoding="utf-8")
    (source_home / "workspace" / "script.py").write_text("print('hello world')", encoding="utf-8")

    archive_path = tmp_path / "backups" / "backup_plain.zip"

    # Export
    meta = export_backup(source_home, archive_path)
    assert archive_path.is_file()
    assert meta["encrypted"] is False
    assert meta["manifest"]["file_count"] == 3

    # Restore into fresh home
    target_home = tmp_path / "target_home"
    res = restore_backup(archive_path, target_home)
    assert res["restored"] is True
    assert (target_home / "data" / "settings.json").read_text(encoding="utf-8") == '{"theme": "dark"}'
    assert (target_home / "documents" / "contract.txt").read_text(encoding="utf-8") == "Confidential NDA"
    assert (target_home / "workspace" / "script.py").read_text(encoding="utf-8") == "print('hello world')"


def test_backup_encrypted_roundtrip(tmp_path):
    source_home = tmp_path / "source_enc"
    (source_home / "data").mkdir(parents=True)
    (source_home / "data" / "vault.json").write_text('{"secret_key": "xyz123"}', encoding="utf-8")

    archive_path = tmp_path / "backups" / "backup_enc.kkbak"
    passphrase = "super-secret-user-passphrase!"

    # Export with passphrase
    meta = export_backup(source_home, archive_path, passphrase=passphrase)
    assert archive_path.is_file()
    assert meta["encrypted"] is True

    target_home = tmp_path / "target_enc"

    # Attempt restore with missing passphrase
    with pytest.raises(Validation, match="Passphrase is required"):
        restore_backup(archive_path, target_home)

    # Attempt restore with wrong passphrase
    with pytest.raises(Validation, match="Incorrect passphrase"):
        restore_backup(archive_path, target_home, passphrase="wrong-passphrase")

    # Restore with correct passphrase
    res = restore_backup(archive_path, target_home, passphrase=passphrase)
    assert res["restored"] is True
    assert (target_home / "data" / "vault.json").read_text(encoding="utf-8") == '{"secret_key": "xyz123"}'


def test_backup_traversal_rejected(tmp_path):
    # Craft a malicious zip with traversal
    zip_bytes = io.BytesIO()
    with zipfile.ZipFile(zip_bytes, "w") as zf:
        zf.writestr("manifest.json", '{"version": 1}')
        zf.writestr("../../evil.bat", "calc.exe")

    bad_archive = tmp_path / "malicious.zip"
    bad_archive.write_bytes(zip_bytes.getvalue())

    dest_home = tmp_path / "dest"
    with pytest.raises(Validation, match="path traversal"):
        restore_backup(bad_archive, dest_home)


def test_apply_retention_policy(tmp_path):
    home = tmp_path / "home_retention"
    logs_dir = home / "logs"
    logs_dir.mkdir(parents=True)

    # Create one recent log and one old log
    recent_log = logs_dir / "recent.log"
    recent_log.write_text("recent log", encoding="utf-8")

    old_log = logs_dir / "old.log"
    old_log.write_text("old log", encoding="utf-8")
    # Set old mtime to 60 days ago
    old_time = time.time() - (60 * 86400)
    import os
    os.utime(old_log, (old_time, old_time))

    # Apply policy with 14 days log retention
    res = apply_retention_policy(home, retention_days={"logs": 14})
    assert res["logs_removed"] == 1
    assert recent_log.exists()
    assert not old_log.exists()


def test_delete_everything(tmp_path):
    home = tmp_path / "home_reset"
    (home / "documents").mkdir(parents=True)
    (home / "documents" / "doc.txt").write_text("will be deleted", encoding="utf-8")
    (home / "workspace").mkdir(parents=True)
    (home / "workspace" / "app.py").write_text("will be deleted", encoding="utf-8")

    db_path = home / "data" / "store.db"
    db_path.parent.mkdir(parents=True)
    store = Store(str(db_path))
    store.create_task("chat", "user", "Do something")

    # Invalid token rejected
    with pytest.raises(Validation, match="Invalid confirmation token"):
        delete_everything(home, confirm_token="wrong-token", store=store)

    assert (home / "documents" / "doc.txt").exists()

    # Valid token wipes everything
    res = delete_everything(home, confirm_token="DELETE-EVERYTHING-CONFIRM", store=store)
    assert res["deleted"] is True
    assert not (home / "documents" / "doc.txt").exists()
    assert not (home / "workspace" / "app.py").exists()

    # Store tasks are emptied
    count = store.conn.execute("select count(*) from task").fetchone()[0]
    assert count == 0
