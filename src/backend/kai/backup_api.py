"""Scheduled backups + the /api/backups router (production readiness).

* A daily scheduler job (`backup`) writes `<state>/backups/kai-backup-<YYYYMMDD-HHMMSS>-auto.zip` and prunes old ones:
  the newest `backup.keep` (default 7) automatic backups plus the newest one of each of the last 4 ISO weeks.
* Settings keys: `backup.enabled` (default on), `backup.hour` (0-23, default 3), `backup.keep` (1-60, default 7).
* Encryption only when `KAI_BACKUP_PASSPHRASE` is set (from `.env`); the passphrase is never logged or returned.
* Restore never touches the live database: the archive is decrypted and validated now, staged as
  `<state>/backups/.restore-pending.zip`, and applied by `apply_pending_restore()` on the next start, before the
  store opens (a `prerestore` safety backup of the current state is taken first).
"""
import datetime
import json
import logging
import os
import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .backup import MAGIC_ENCRYPTED, export_backup, read_backup, restore_backup
from .errors import NotFound, Validation
from .paths import state_dir
from .xcall import xcall

log = logging.getLogger("kai.backup")

PASSPHRASE_ENV = "KAI_BACKUP_PASSPHRASE"
NAME_RE = re.compile(r"^kai-backup-(\d{8}-\d{6})(?:-(\d{1,3}))?-(auto|manual|prerestore)\.(zip|kbak)$")
PENDING_ZIP, PENDING_META = ".restore-pending.zip", ".restore-pending.json"
WEEKLY_KEEP = 4
DEFAULTS = {"enabled": True, "hour": 3, "keep": 7}


def _utc_now():
    return datetime.datetime.now(datetime.UTC)


def backups_dir(home) -> Path:
    return state_dir(home) / "backups"


def _passphrase() -> str:
    return os.environ.get(PASSPHRASE_ENV, "")


def check_name(name: str) -> re.Match:
    """Strict allow-list: only names this module creates. Anything else (paths, `..`, other files) is refused."""
    m = NAME_RE.fullmatch(name or "")
    if not m:
        raise Validation("Not a backup name.", "Pick a backup from the list.")
    return m


def _stamp(m: re.Match) -> datetime.datetime:
    return datetime.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=datetime.UTC)


def _new_name(folder: Path, now: datetime.datetime, kind: str, encrypted: bool) -> str:
    ext = "kbak" if encrypted else "zip"
    base = f"kai-backup-{now:%Y%m%d-%H%M%S}"
    name, n = f"{base}-{kind}.{ext}", 1
    while (folder / name).exists():
        name, n = f"{base}-{n}-{kind}.{ext}", n + 1
    return name


def _export(home, folder: Path, now, kind: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    secret = _passphrase()
    name = _new_name(folder, now, kind, bool(secret))
    tmp = folder / f".{name}.part"
    try:
        export_backup(home, tmp, passphrase=secret)
        tmp.replace(folder / name)  # atomic: a half-written archive never shows up in the list
    finally:
        tmp.unlink(missing_ok=True)
    return folder / name


class BackupManager:
    def __init__(self, home, store, audit=None, clock=_utc_now):
        self.home, self.st, self.audit, self.clock = Path(home), store, audit, clock
        self.dir = backups_dir(home)

    # ------------------------------------------------------------------ settings
    def settings(self) -> dict:
        g = self.st.get_setting
        enabled = g("backup.enabled", DEFAULTS["enabled"])
        try:
            hour = min(23, max(0, int(g("backup.hour", DEFAULTS["hour"]))))
        except (TypeError, ValueError):
            hour = DEFAULTS["hour"]
        try:
            keep = min(60, max(1, int(g("backup.keep", DEFAULTS["keep"]))))
        except (TypeError, ValueError):
            keep = DEFAULTS["keep"]
        return {"enabled": enabled not in (False, 0, "0", "false", "off"), "hour": hour, "keep": keep}

    def save_settings(self, enabled=None, hour=None, keep=None) -> dict:
        if hour is not None and not 0 <= int(hour) <= 23:
            raise Validation("Backup hour must be between 0 and 23.")
        if keep is not None and not 1 <= int(keep) <= 60:
            raise Validation("Keep between 1 and 60 daily backups.")
        for key, v in (("enabled", enabled), ("hour", hour), ("keep", keep)):
            if v is not None:
                self.st.set_setting(f"backup.{key}", bool(v) if key == "enabled" else int(v))
        self._audit("backup.settings", "settings", meta={k: v for k, v in self.settings().items()})
        return self.settings()

    def at(self) -> str:
        """Scheduler time ('HH:MM'); follows `backup.hour`."""
        return f"{self.settings()['hour']:02d}:00"

    # ------------------------------------------------------------------ listing
    def _entries(self) -> list[tuple[re.Match, Path]]:
        if not self.dir.is_dir():
            return []
        out = [(m, p) for p in self.dir.iterdir() if p.is_file() and (m := NAME_RE.fullmatch(p.name))]
        return sorted(out, key=lambda e: (e[0].group(1), int(e[0].group(2) or 0)), reverse=True)

    def _row(self, m, p: Path) -> dict:
        size = p.stat().st_size
        with p.open("rb") as f:
            encrypted = f.read(len(MAGIC_ENCRYPTED)) == MAGIC_ENCRYPTED
        return {"name": p.name, "size_bytes": size, "created_at": _stamp(m).isoformat(), "kind": m.group(3), "encrypted": encrypted}

    def list(self) -> dict:
        return {"backups": [self._row(m, p) for m, p in self._entries()], "pending_restore": self.pending(),
                "settings": self.settings(), "encryption": bool(_passphrase())}

    def path_of(self, name: str) -> Path:
        check_name(name)
        p = (self.dir / name).resolve()
        if p.parent != self.dir.resolve() or not p.is_file():
            raise NotFound("That backup does not exist.")
        return p

    # ------------------------------------------------------------------ actions
    def create(self, kind="manual") -> dict:
        p = _export(self.home, self.dir, self.clock(), kind)
        row = self._row(NAME_RE.fullmatch(p.name), p)
        self._audit("backup.create", p.name, meta={"kind": kind, "size_bytes": row["size_bytes"]})
        log.info("backup written: %s (%d bytes)", p.name, row["size_bytes"])
        return row

    def run_scheduled(self, day=None) -> dict:
        """The daily job. Off -> no-op (the job still counts as done for today)."""
        if not self.settings()["enabled"]:
            return {"skipped": True}
        row = self.create(kind="auto")
        return {"backup": row, "pruned": self.prune()}

    def prune(self) -> list[str]:
        """Keep the newest `keep` automatic backups plus the newest automatic backup of each of the last 4 ISO weeks."""
        autos = [(m, p) for m, p in self._entries() if m.group(3) == "auto"]  # newest first
        keep = {p.name for _, p in autos[: self.settings()["keep"]]}
        weeks: dict = {}
        for m, p in autos:
            wk = _stamp(m).isocalendar()[:2]
            if wk not in weeks and len(weeks) < WEEKLY_KEEP:
                weeks[wk] = p.name
        keep |= set(weeks.values())
        removed = []
        for _, p in autos:
            if p.name not in keep:
                p.unlink(missing_ok=True)
                removed.append(p.name)
        if removed:
            self._audit("backup.prune", f"{len(removed)} removed", meta={"removed": removed})
        return removed

    def delete(self, name: str) -> dict:
        p = self.path_of(name)
        p.unlink()
        self._audit("backup.delete", name)
        return {"deleted": name}

    def stage_restore(self, name: str, passphrase: str = "") -> dict:
        """Decrypt + validate now; apply on the next start (the live database is never overwritten while open)."""
        p = self.path_of(name)
        raw, manifest = read_backup(p, passphrase or _passphrase())
        tmp = self.dir / f"{PENDING_ZIP}.part"
        tmp.write_bytes(raw)
        tmp.replace(self.dir / PENDING_ZIP)
        meta = {"name": name, "staged_at": self.clock().isoformat(), "created_at": manifest.get("created_at"),
                "file_count": manifest.get("file_count")}
        (self.dir / PENDING_META).write_text(json.dumps(meta), encoding="utf-8")
        self._audit("backup.restore.stage", name)
        return {"staged": True, "restart_required": True, "pending_restore": meta}

    def cancel_restore(self) -> dict:
        had = (self.dir / PENDING_ZIP).exists()
        (self.dir / PENDING_ZIP).unlink(missing_ok=True)
        (self.dir / PENDING_META).unlink(missing_ok=True)
        if had:
            self._audit("backup.restore.cancel", "pending")
        return {"cancelled": had}

    def pending(self) -> dict | None:
        if not (self.dir / PENDING_ZIP).is_file():
            return None
        try:
            return json.loads((self.dir / PENDING_META).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"name": None}

    def _audit(self, action, target, outcome="ok", meta=None):
        if self.audit is not None:
            self.audit.record("user" if action != "backup.prune" else "scheduler", action, target, outcome, meta=meta)


def apply_pending_restore(home, clock=_utc_now) -> dict | None:
    """Call at startup BEFORE the store opens. Applies a staged restore once; a failure is logged and the staged
    archive is set aside (`.restore-failed.zip`) so a bad archive can never cause a restart loop."""
    folder = backups_dir(home)
    staged = folder / PENDING_ZIP
    if not staged.is_file():
        return None
    try:
        safety = _export(home, folder, clock(), "prerestore")
        res = restore_backup(staged, home)
        log.warning("restored backup staged at %s (safety copy of the previous state: %s)", staged.name, safety.name)
        staged.unlink(missing_ok=True)
        (folder / PENDING_META).unlink(missing_ok=True)
        return {**res, "safety_backup": safety.name}
    except Exception:  # noqa: BLE001 - startup must go on with the current state
        log.exception("staged restore failed; keeping the current state")
        staged.replace(folder / ".restore-failed.zip")
        (folder / PENDING_META).unlink(missing_ok=True)
        return {"restored": False}


class RestoreBody(BaseModel):
    confirm: bool = False
    passphrase: str = ""


class SettingsBody(BaseModel):
    enabled: bool | None = None
    hour: int | None = None
    keep: int | None = None


def make_backup_api(mgr: BackupManager) -> APIRouter:
    r = APIRouter()

    @r.get("/api/backups")
    async def list_backups():
        return await xcall(mgr.list)

    @r.post("/api/backups")
    async def backup_now():
        return await xcall(mgr.create, "manual")

    @r.put("/api/backups/settings")
    async def save_settings(b: SettingsBody):
        return await xcall(mgr.save_settings, b.enabled, b.hour, b.keep)

    @r.delete("/api/backups/pending-restore")
    async def cancel_restore():
        return await xcall(mgr.cancel_restore)

    @r.get("/api/backups/{name}")
    async def download(name: str):
        p = await xcall(mgr.path_of, name)
        await xcall(mgr._audit, "backup.download", name)
        return FileResponse(p, filename=name, media_type="application/octet-stream")

    @r.post("/api/backups/{name}/restore")
    async def restore(name: str, b: RestoreBody):
        check_name(name)
        if not b.confirm:
            raise Validation("Restoring replaces everything Kai knows with this backup.", "Send confirm: true to go ahead.")
        return await xcall(mgr.stage_restore, name, b.passphrase)

    @r.delete("/api/backups/{name}")
    async def delete(name: str):
        return await xcall(mgr.delete, name)

    return r
