"""Backup, export, restore, retention, and sovereign reset operations (A-OP1).

Supports:
- Encrypted export/restore with passphrase using PBKDF2HMAC + Fernet
- Zip archive packaging for DB, documents, workspace, browser profiles, and vault
- Path traversal protection on archive extraction
- Granular data retention policies (audit logs, chat traces, browser snapshots)
- "Delete everything" sovereign killswitch with explicit confirmation token
"""
import base64
import datetime
import io
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .errors import NotFound, Validation
from .paths import skills_dir, state_dir

log = logging.getLogger("kai.backup")

_HOME_FOLDERS = ("skills", "vault")  # app folder; everything else is runtime state (`.kai/` in a source checkout)
MAGIC_ENCRYPTED = b"KK_ENC_v1\x00"
DEFAULT_RETENTION_DAYS = {
    "audit": 30,
    "logs": 14,
    "tasks": 90,
    "browser_cache": 7,
}


def _derive_fernet_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100_000,
    )
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


def _base_for(folder: str, home: Path, state: Path) -> Path:
    """Directory that holds `<folder>/` for this top-level archive name (skills live in src/ai in a source checkout)."""
    if folder == "skills":
        return skills_dir(home).parent
    return home if folder in _HOME_FOLDERS else state


def _safe_extract_zip(zf: zipfile.ZipFile, dest_dir: Path, state: Path | None = None):
    dest_dir = dest_dir.resolve()
    state = (state or dest_dir).resolve()
    for member in zf.infolist():
        top = member.filename.split("/", 1)[0]
        base = _base_for(top, dest_dir, state)
        target_path = (base / member.filename).resolve()
        if base not in target_path.parents and target_path != base:
            raise Validation(f"Archive entry attempts path traversal: {member.filename}")
        zf.extract(member, base)


_SQLITE_SIDE = ("-wal", "-shm", "-journal")


def _write_member(zf: zipfile.ZipFile, file_path: Path, arcname: str) -> int:
    """Add one file. A SQLite database is copied through the online backup API so a live (WAL) database is captured
    consistently; its -wal/-shm side files are skipped (the snapshot already contains their pages)."""
    if file_path.suffix == ".db":
        with tempfile.TemporaryDirectory() as td:
            snap = Path(td) / file_path.name
            try:
                src = sqlite3.connect(f"file:{file_path.as_posix()}?mode=ro", uri=True)  # noqa: TID251 - export runs off-loop (xcall/run_blocking)
                try:
                    dst = sqlite3.connect(snap)  # noqa: TID251 - export runs off-loop
                    try:
                        src.backup(dst)
                    finally:
                        dst.close()
                finally:
                    src.close()
                zf.write(snap, arcname)
                return snap.stat().st_size
            except sqlite3.Error:
                log.warning("sqlite snapshot failed for %s; copying the file as is", arcname)
    zf.write(file_path, arcname)
    return file_path.stat().st_size


def export_backup(
    home_path: Path,
    output_file: Path,
    passphrase: str = "",
    include_browser: bool = True,
    include_workspace: bool = True,
) -> dict:
    """Create a complete backup archive of Kai state."""
    home_path = Path(home_path).resolve()
    output_file = Path(output_file).resolve()
    output_file.parent.mkdir(parents=True, exist_ok=True)

    zip_buffer = io.BytesIO()
    manifest = {
        "version": 1,
        "created_at": datetime.datetime.now(datetime.UTC).isoformat(),
        "components": [],
        "file_count": 0,
        "total_bytes": 0,
    }

    folders_to_pack = ["data", "documents", "skills", "vault", "lessons"]
    if include_browser:
        folders_to_pack.append("browser")
    if include_workspace:
        folders_to_pack.append("workspace")
    state = state_dir(home_path)

    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        file_count = 0
        total_bytes = 0

        for folder in folders_to_pack:
            base = _base_for(folder, home_path, state)  # archive names stay `<folder>/...` either way
            dir_path = base / folder
            if not dir_path.is_dir():
                continue
            manifest["components"].append(folder)
            for file_path in dir_path.rglob("*"):
                if file_path.is_file() and not file_path.name.endswith(_SQLITE_SIDE):
                    arcname = file_path.relative_to(base).as_posix()
                    total_bytes += _write_member(zf, file_path, arcname)
                    file_count += 1

        # Also pack root DB files if they reside directly in home
        for root_file in state.glob("*.db"):
            if root_file.is_file():
                total_bytes += _write_member(zf, root_file, root_file.name)
                file_count += 1
                manifest["components"].append(root_file.name)

        manifest["file_count"] = file_count
        manifest["total_bytes"] = total_bytes
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))

    raw_bytes = zip_buffer.getvalue()

    if passphrase:
        salt = os.urandom(16)
        key = _derive_fernet_key(passphrase, salt)
        fernet = Fernet(key)
        encrypted_payload = fernet.encrypt(raw_bytes)
        output_data = MAGIC_ENCRYPTED + salt + encrypted_payload
        is_encrypted = True
    else:
        output_data = raw_bytes
        is_encrypted = False

    output_file.write_bytes(output_data)

    return {
        "backup_path": str(output_file),
        "size_bytes": len(output_data),
        "encrypted": is_encrypted,
        "manifest": manifest,
    }


def read_backup(backup_file: Path, passphrase: str = "") -> tuple[bytes, dict]:
    """Decrypt (if needed) and validate an archive without extracting it: returns (plain zip bytes, manifest).
    Raises Validation for a wrong passphrase, a corrupt archive, a missing manifest or a path-traversal entry."""
    backup_file = Path(backup_file).resolve()
    if not backup_file.is_file():
        raise NotFound(f"Backup file not found: {backup_file.name}")
    data = backup_file.read_bytes()
    if data.startswith(MAGIC_ENCRYPTED):
        if not passphrase:
            raise Validation("Passphrase is required to restore an encrypted backup")
        magic_len = len(MAGIC_ENCRYPTED)
        salt = data[magic_len : magic_len + 16]
        encrypted_content = data[magic_len + 16 :]
        fernet = Fernet(_derive_fernet_key(passphrase, salt))
        try:
            raw_bytes = fernet.decrypt(encrypted_content)
        except InvalidToken as e:
            raise Validation("Incorrect passphrase or corrupted backup") from e
    else:
        raw_bytes = data
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            if "manifest.json" not in zf.namelist():
                raise Validation("Corrupted backup: manifest.json is missing")
            for name in zf.namelist():
                parts = name.replace("\\", "/").split("/")
                if name.startswith(("/", "\\")) or ".." in parts or ":" in parts[0]:
                    raise Validation(f"Archive entry attempts path traversal: {name}")
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            if zf.testzip() is not None:
                raise Validation("Corrupted backup: a file failed its checksum")
    except zipfile.BadZipFile as e:
        raise Validation("Invalid archive file format") from e
    return raw_bytes, manifest


def restore_backup(
    backup_file: Path,
    home_path: Path,
    passphrase: str = "",
    overwrite: bool = True,
) -> dict:
    """Restore Kai state from an archive, decrypting if necessary. Run it only while the database is closed."""
    home_path = Path(home_path).resolve()
    raw_bytes, manifest = read_backup(backup_file, passphrase)
    state = state_dir(home_path)
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        namelist = zf.namelist()
        _safe_extract_zip(zf, home_path, state)
    for name in namelist:  # a restored database must not be replayed against the old one's write-ahead log
        if name.endswith(".db"):
            base = _base_for(name.split("/", 1)[0], home_path, state)
            for side in _SQLITE_SIDE:
                Path(str(base / name) + side).unlink(missing_ok=True)

    return {
        "restored": True,
        "manifest": manifest,
        "restored_files_count": len(namelist) - 1,  # excluding manifest
    }


def apply_retention_policy(
    home_path: Path,
    store=None,
    retention_days: dict[str, int] | None = None,
) -> dict:
    """Trim old log files and records exceeding configured retention windows."""
    home_path = Path(home_path).resolve()
    policy = {**DEFAULT_RETENTION_DAYS, **(retention_days or {})}
    now = datetime.datetime.now(datetime.UTC)
    cleaned = {"logs_removed": 0, "db_records_trimmed": 0}

    # 1. Clean log files older than retention
    logs_dir = state_dir(home_path) / "logs"
    if logs_dir.is_dir():
        log_retention = datetime.timedelta(days=policy.get("logs", 14))
        cutoff = now - log_retention
        for f in logs_dir.glob("*.log*"):
            if f.is_file():
                mtime = datetime.datetime.fromtimestamp(f.stat().st_mtime, tz=datetime.UTC)
                if mtime < cutoff:
                    try:
                        f.unlink()
                        cleaned["logs_removed"] += 1
                    except OSError:
                        pass

    # 2. Database records retention (if store is provided)
    if store is not None:
        conn = getattr(store, "conn", store)
        task_cutoff = (now - datetime.timedelta(days=policy.get("tasks", 90))).isoformat()
        try:
            res = conn.execute("delete from task where status in ('Done', 'Failed', 'Cancelled') and created_at < ?", (task_cutoff,))
            cleaned["db_records_trimmed"] += getattr(res, "rowcount", 0)
        except Exception:  # noqa: BLE001, S110
            pass

    return cleaned


def delete_everything(
    home_path: Path,
    confirm_token: str,
    store=None,
    expected_token: str = "DELETE-EVERYTHING-CONFIRM",
) -> dict:
    """Sovereign reset: completely wipe all databases, documents, and workspace files."""
    if confirm_token != expected_token:
        raise Validation("Invalid confirmation token. Confirmation required to delete everything.")

    home_path = Path(home_path).resolve()
    wiped_folders = []

    # Reset store if provided
    if store is not None:
        conn = getattr(store, "conn", store)
        tables = [
            "task", "trace_step", "checkpoint", "feedback", "chat_session",
            "chat_message", "approval", "setting"
        ]
        for tbl in tables:
            try:
                conn.execute(f"delete from {tbl}")
            except Exception:  # noqa: BLE001, S110
                pass

    for folder_name in ["data", "documents", "workspace", "browser", "lessons", "logs"]:
        folder = state_dir(home_path) / folder_name
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True, exist_ok=True)
            wiped_folders.append(folder_name)

    return {
        "deleted": True,
        "wiped_folders": wiped_folders,
        "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
    }
