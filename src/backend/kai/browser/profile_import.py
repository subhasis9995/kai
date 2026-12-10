"""Opt-in cookie import from the user's own Chrome/Edge profile (X-B8). Cookies only - never passwords (the `Login Data`
file is not touched), never anything for a domain the user did not name. Everything stays on this PC.

Consent = the caller names exact domains; nothing is copied for any other host. Imported domains are remembered so the
browser tools can treat those sites as tainted (actions on them are always reviewed), and `wipe` removes the cookies again.
Values are decrypted by an injected `decrypt(blob, host) -> str | None`; the default (Windows DPAPI + AES-GCM, `v10`) is the
only built-in. Chrome's newer app-bound `v20` cookies cannot be decrypted by another program: they are counted as
`skipped_undecryptable`, never faked."""
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from ..errors import PolicyDenied, Validation
from ..store import dbcall

log = logging.getLogger("kai.browser.import")
SETTING = "browser.imported_domains"
WIN_EPOCH = 11644473600
_DOMAIN = re.compile(r"^(?=.{3,253}$)([a-z0-9-]+\.)+[a-z0-9-]+$")
MAX_DOMAINS = 20
_BROWSERS = {"chrome": ("Google", "Chrome"), "edge": ("Microsoft", "Edge")}


def locate_profiles(platform: str | None = None) -> list[dict]:
    """Cookie databases of Windows Chrome/Edge profiles that really exist (probe: empty list elsewhere)."""
    if (platform or sys.platform) != "win32":
        return []
    base = os.environ.get("LOCALAPPDATA")
    if not base:
        return []
    out = []
    for browser, (vendor, name) in _BROWSERS.items():
        user_data = Path(base) / vendor / name / "User Data"
        if not user_data.is_dir():
            continue
        for prof in sorted(user_data.iterdir()):
            cookies = prof / "Network" / "Cookies"
            if prof.is_dir() and cookies.is_file():
                out.append({"browser": browser, "profile": prof.name, "path": str(cookies)})
    return out


def _norm_domains(domains) -> list[str]:
    if not isinstance(domains, (list, tuple)) or not domains:
        raise PolicyDenied("importing cookies needs your consent naming each site", "List the exact domains to import")
    if len(domains) > MAX_DOMAINS:
        raise Validation(f"at most {MAX_DOMAINS} domains per import")
    out = []
    for d in domains:
        d = str(d).strip().lower().lstrip(".")
        if not _DOMAIN.match(d):
            raise Validation(f"{d!r} is not a specific site", "Name full domains like shop.example.com (no wildcards, no bare TLDs)")
        out.append(d)
    return sorted(set(out))


def _match(host_key: str, d: str) -> bool:
    h = host_key.lstrip(".").lower()
    return h == d or h.endswith("." + d)


def _windows_decryptor(cookie_db: Path):
    """v10 cookies: AES-256-GCM with the key DPAPI-protected in `Local State`. Not exercised by the test suite."""
    if sys.platform != "win32":
        return None
    try:
        import base64  # noqa: PLC0415
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: PLC0415
        state = json.loads((cookie_db.parents[2] / "Local State").read_text(encoding="utf-8"))
        raw = base64.b64decode(state["os_crypt"]["encrypted_key"])[5:]   # strip the "DPAPI" prefix

        class Blob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
        src = Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw, len(raw)), ctypes.POINTER(ctypes.c_char)))
        dst = Blob()
        if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
            return None
        key = ctypes.string_at(dst.pbData, dst.cbData)
    except Exception:  # noqa: BLE001 - no key means nothing is decryptable; the import reports it
        log.info("could not read the profile's cookie key", exc_info=True)
        return None

    def decrypt(blob: bytes, host: str) -> str | None:
        if blob[:3] != b"v10":
            return None  # v20 (app-bound) and anything else
        try:
            return AESGCM(key).decrypt(blob[3:15], blob[15:], None).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return None
    return decrypt


class ProfileImporter:
    def __init__(self, browser, store, audit=None, decrypt=None):
        """`browser` needs import_cookies(sid, rows) and wipe_cookies(sid, domains) (BrowserManager)."""
        self.b, self.st, self.audit, self.decrypt = browser, store, audit, decrypt

    # ---- imported-domain registry --------------------------------------------------------------------------------
    def imported_domains(self) -> list[str]:
        return list(self.st.get_setting(SETTING, []) or [])

    def is_imported(self, host: str) -> bool:
        h = (host or "").lower()
        return any(h == d or h.endswith("." + d) for d in self.imported_domains())

    # ---- reading the profile ---------------------------------------------------------------------------------------
    @staticmethod
    def _rows(db_path: str, domains: list[str]) -> list[sqlite3.Row]:
        p = Path(db_path)
        if not p.is_file():
            raise Validation("no cookie database at that path")
        tmp = Path(tempfile.mkdtemp(prefix="kai-cookies-"))
        try:
            shutil.copy2(p, tmp / "c.db")  # the browser keeps the original locked
            con = sqlite3.connect(f"file:{(tmp / 'c.db').as_posix()}?mode=ro", uri=True)  # noqa: TID251 - one-shot read of a copied foreign DB, off-loop (dbcall)
            con.row_factory = sqlite3.Row
            try:
                rows = con.execute("select host_key, name, value, encrypted_value, path, expires_utc, is_secure, is_httponly,"
                                   " samesite from cookies").fetchall()
            finally:
                con.close()
        except sqlite3.DatabaseError as e:
            raise Validation("that file is not a Chromium cookie database") from e
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return [r for r in rows if any(_match(r["host_key"], d) for d in domains)]

    def preview(self, db_path: str, domains) -> dict:
        ds = _norm_domains(domains)
        rows = self._rows(db_path, ds)
        per = {d: sum(1 for r in rows if _match(r["host_key"], d)) for d in ds}
        return {"domains": per, "total": len(rows)}   # counts only: values are not shown

    # ---- import / wipe ---------------------------------------------------------------------------------------------
    @dbcall
    def import_cookies(self, sid: str, db_path: str, domains) -> dict:
        ds = _norm_domains(domains)
        rows = self._rows(db_path, ds)
        decrypt = self.decrypt or _windows_decryptor(Path(db_path))
        out, skipped = [], 0
        for r in rows:
            value = r["value"]
            if not value and r["encrypted_value"]:
                value = decrypt(bytes(r["encrypted_value"]), r["host_key"]) if decrypt else None
                if value is None:
                    skipped += 1
                    continue
            exp = r["expires_utc"]
            cookie = {"name": r["name"], "value": value, "domain": r["host_key"], "path": r["path"] or "/",
                      "secure": bool(r["is_secure"]), "httpOnly": bool(r["is_httponly"])}
            if exp:
                cookie["expires"] = max(0.0, exp / 1_000_000 - WIN_EPOCH)
                if cookie["expires"] < time.time():
                    continue
            out.append(cookie)
        n = self.b.import_cookies(sid, out)
        known = sorted(set(self.imported_domains()) | set(ds))
        self.st.set_setting(SETTING, known)
        if self.audit:
            self.audit.record("user", "profile.import", ",".join(ds), meta={"imported": n, "skipped_undecryptable": skipped})
        return {"imported": n, "skipped_undecryptable": skipped, "domains": ds}

    @dbcall
    def wipe(self, sid: str) -> dict:
        ds = self.imported_domains()
        if ds:
            self.b.wipe_cookies(sid, ds)
        self.st.set_setting(SETTING, [])
        if self.audit and ds:
            self.audit.record("user", "profile.import.wipe", ",".join(ds))
        return {"wiped": ds}
