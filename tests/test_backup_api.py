"""Scheduled backups, retention, the /api/backups router and staged restore (production readiness)."""
import datetime
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from kai.audit import Audit
from kai.backup_api import (
    PENDING_ZIP,
    BackupManager,
    apply_pending_restore,
    check_name,
    make_backup_api,
)
from kai.errors import Validation, install_handlers
from kai.profile import ProfileStore
from kai.scheduler import Scheduler
from kai.store import Store

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def utc(y, m, d, hh, mm, ss=0):
    return datetime.datetime(y, m, d, hh, mm, ss, tzinfo=IST).astimezone(datetime.UTC)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("KAI_BACKUP_PASSPHRASE", raising=False)
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    (home / "documents").mkdir()
    (home / "documents" / "note.txt").write_text("v1", encoding="utf-8")
    st = Store(home / "data" / "kai.db")
    clock = Clock(utc(2026, 11, 30, 2, 0))
    mgr = BackupManager(home, st, Audit(st), clock=clock)
    return home, st, clock, mgr


def audit_actions(st):
    return [r["action"] for r in st.conn.execute("select action from audit order by id")]


def client(mgr):
    app = FastAPI()
    install_handlers(app)
    app.include_router(make_backup_api(mgr))
    return TestClient(app)


# ---------------------------------------------------------------------- scheduling
async def test_daily_job_runs_at_backup_hour_with_fake_clock(env):
    home, st, clock, mgr = env
    st.set_setting("backup.hour", 3)
    s = Scheduler(st, Audit(st), ProfileStore(st), clock=clock)
    s.register("backup", mgr.run_scheduled, mgr.at)
    assert await s.tick() == []                      # 02:00 IST: not due
    clock.t = utc(2026, 11, 30, 3, 1)
    assert await s.tick() == ["backup"]
    assert [b["kind"] for b in mgr.list()["backups"]] == ["auto"]
    clock.t = utc(2026, 11, 30, 9, 0)
    assert await s.tick() == []                      # once per day
    st.set_setting("backup.hour", 22)                # the job follows the setting
    clock.t = utc(2026, 12, 1, 21, 0)
    assert await s.tick() == []
    clock.t = utc(2026, 12, 1, 22, 5)
    assert await s.tick() == ["backup"]
    assert len(mgr.list()["backups"]) == 2


def test_disabled_setting_skips_backup(env):
    _, st, _, mgr = env
    st.set_setting("backup.enabled", False)
    assert mgr.run_scheduled() == {"skipped": True}
    assert mgr.list()["backups"] == []


def test_settings_defaults_and_validation(env):
    _, _, _, mgr = env
    assert mgr.settings() == {"enabled": True, "hour": 3, "keep": 7}
    assert mgr.at() == "03:00"
    with pytest.raises(Validation):
        mgr.save_settings(hour=24)
    with pytest.raises(Validation):
        mgr.save_settings(keep=0)
    assert mgr.save_settings(enabled=False, hour=5, keep=3) == {"enabled": False, "hour": 5, "keep": 3}


def test_retention_keeps_daily_plus_weekly(env):
    _, st, clock, mgr = env
    st.set_setting("backup.keep", 3)
    start = utc(2026, 10, 1, 3, 0)
    for i in range(40):                              # 40 consecutive daily backups
        clock.t = start + datetime.timedelta(days=i)
        mgr.create(kind="auto")
    clock.t = start
    mgr.create(kind="manual")                        # manual backups are never pruned
    removed = mgr.prune()
    left = mgr.list()["backups"]
    autos = [b for b in left if b["kind"] == "auto"]
    days = sorted(b["created_at"][:10] for b in autos)
    newest3 = sorted((start + datetime.timedelta(days=i)).astimezone(datetime.UTC).date().isoformat() for i in (37, 38, 39))
    assert set(newest3) <= set(days)
    weeks = {datetime.date.fromisoformat(d).isocalendar()[:2] for d in days}
    assert len(weeks) == 4 and len(autos) <= 3 + 4
    assert len(removed) == 40 - len(autos)
    assert any(b["kind"] == "manual" for b in left)
    assert "backup.prune" in audit_actions(st)


def test_encrypted_when_passphrase_env_set(env, monkeypatch, caplog):
    _, _, _, mgr = env
    monkeypatch.setenv("KAI_BACKUP_PASSPHRASE", "hunter2-secret")
    row = mgr.create()
    assert row["encrypted"] and row["name"].endswith(".kbak")
    assert mgr.list()["encryption"] is True
    assert "hunter2-secret" not in caplog.text


# ---------------------------------------------------------------------- names
@pytest.mark.parametrize("bad", ["../kai.db", "..\\data\\kai.db", "kai-backup-20261130-030000-auto.zip/../../x",
                                 "kai.db", "kai-backup-20261130-030000-auto.exe", "/etc/passwd", "C:\\x.zip", ""])
def test_check_name_refuses_anything_else(bad):
    with pytest.raises(Validation):
        check_name(bad)


def test_check_name_accepts_own_names():
    assert check_name("kai-backup-20261130-030000-auto.zip")
    assert check_name("kai-backup-20261130-030000-1-manual.kbak")


def test_api_list_create_download_delete(env):
    _, st, _, mgr = env
    c = client(mgr)
    assert c.get("/api/backups").json()["backups"] == []
    made = c.post("/api/backups").json()
    name = made["name"]
    lst = c.get("/api/backups").json()
    assert lst["backups"][0]["name"] == name and lst["backups"][0]["size_bytes"] > 0 and lst["settings"]["keep"] == 7
    r = c.get(f"/api/backups/{name}")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert c.delete(f"/api/backups/{name}").json() == {"deleted": name}
    assert c.get(f"/api/backups/{name}").status_code == 404
    acts = audit_actions(st)
    assert {"backup.create", "backup.download", "backup.delete"} <= set(acts)


def test_api_refuses_traversal(env, tmp_path):
    home, _, _, mgr = env
    c = client(mgr)
    (home / "secret.txt").write_text("x", encoding="utf-8")
    for name in ["..%2Fsecret.txt", "..%5Csecret.txt", "secret.txt", "kai.db"]:
        r = c.get(f"/api/backups/{name}")
        assert r.status_code in (400, 404, 422), name
        assert c.delete(f"/api/backups/{name}").status_code in (400, 404, 405, 422), name
    assert (home / "secret.txt").exists() and (home / "data" / "kai.db").exists()


def test_api_settings_roundtrip(env):
    _, _, _, mgr = env
    c = client(mgr)
    assert c.put("/api/backups/settings", json={"hour": 4, "keep": 10}).json() == {"enabled": True, "hour": 4, "keep": 10}
    assert c.put("/api/backups/settings", json={"hour": 99}).status_code == 400


# ---------------------------------------------------------------------- restore
def test_restore_requires_confirm_then_stages_and_applies_on_start(env):
    home, st, clock, mgr = env
    c = client(mgr)
    name = c.post("/api/backups").json()["name"]
    (home / "documents" / "note.txt").write_text("v2", encoding="utf-8")

    r = c.post(f"/api/backups/{name}/restore", json={})
    assert r.status_code == 400 and not (mgr.dir / PENDING_ZIP).exists()
    r = c.post(f"/api/backups/{name}/restore", json={"confirm": True}).json()
    assert r["staged"] and r["restart_required"]
    assert c.get("/api/backups").json()["pending_restore"]["name"] == name
    assert (home / "documents" / "note.txt").read_text(encoding="utf-8") == "v2"   # live state untouched until restart

    st.conn._raw.close()
    clock.t = utc(2026, 11, 30, 4, 0)
    res = apply_pending_restore(home, clock=clock)
    assert res["restored"] and res["safety_backup"].endswith("-prerestore.zip")
    assert (home / "documents" / "note.txt").read_text(encoding="utf-8") == "v1"
    assert not (mgr.dir / PENDING_ZIP).exists()
    assert apply_pending_restore(home) is None                    # applied once
    assert Store(home / "data" / "kai.db").get_setting("missing", "ok") == "ok"   # database opens fine


def test_restore_cancel(env):
    _, _, _, mgr = env
    c = client(mgr)
    name = c.post("/api/backups").json()["name"]
    c.post(f"/api/backups/{name}/restore", json={"confirm": True})
    assert c.delete("/api/backups/pending-restore").json() == {"cancelled": True}
    assert c.get("/api/backups").json()["pending_restore"] is None


def test_restore_encrypted_needs_right_passphrase(env, monkeypatch):
    _, _, _, mgr = env
    monkeypatch.setenv("KAI_BACKUP_PASSPHRASE", "right")
    name = mgr.create()["name"]
    monkeypatch.delenv("KAI_BACKUP_PASSPHRASE")
    c = client(mgr)
    assert c.post(f"/api/backups/{name}/restore", json={"confirm": True}).status_code == 400
    assert c.post(f"/api/backups/{name}/restore", json={"confirm": True, "passphrase": "wrong"}).status_code == 400
    assert c.post(f"/api/backups/{name}/restore", json={"confirm": True, "passphrase": "right"}).json()["staged"]


def test_staging_refuses_traversal_archive(env):
    _, _, _, mgr = env
    mgr.dir.mkdir(parents=True, exist_ok=True)
    evil = mgr.dir / "kai-backup-20261130-030000-manual.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("manifest.json", "{}")
        zf.writestr("../../outside.txt", "pwned")
    with pytest.raises(Validation):
        mgr.stage_restore(evil.name)
    assert not (mgr.dir / PENDING_ZIP).exists()


def test_failed_restore_is_set_aside(env):
    home, st, _, mgr = env
    mgr.dir.mkdir(parents=True, exist_ok=True)
    (mgr.dir / PENDING_ZIP).write_bytes(b"not a zip")
    st.conn._raw.close()
    assert apply_pending_restore(home) == {"restored": False}
    assert not (mgr.dir / PENDING_ZIP).exists() and (mgr.dir / ".restore-failed.zip").exists()
