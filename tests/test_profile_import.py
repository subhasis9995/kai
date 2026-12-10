"""PX-27 / X-B8: opt-in cookie import from a Chromium profile - consent per domain, local only, tainted, wipeable.
Uses a fixture Cookies database; never reads real browser data."""
import sqlite3
import time

import pytest

from kai.audit import Audit
from kai.browser.fixtures import FixtureSite
from kai.browser.manager import BrowserManager
from kai.browser.profile_import import ProfileImporter, locate_profiles
from kai.browser.tools import register_browser_tools
from kai.errors import PolicyDenied, Validation
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import ToolRegistry

WIN_EPOCH = 11644473600


def make_db(path, rows):
    c = sqlite3.connect(path)
    c.execute("create table cookies(host_key text, name text, value text, encrypted_value blob, path text, expires_utc integer,"
              " is_secure integer, is_httponly integer, samesite integer)")
    far = int((time.time() + 86400 + WIN_EPOCH) * 1_000_000)
    for host, name, value, enc in rows:
        c.execute("insert into cookies values(?,?,?,?,?,?,?,?,?)", (host, name, value, enc, "/", far, 0, 0, -1))
    c.commit()
    c.close()


class Sink:
    """Stands in for the browser: records what would be added/cleared."""
    def __init__(self):
        self.added, self.cleared = [], []

    def import_cookies(self, sid, rows):
        self.added += rows
        return len(rows)

    def wipe_cookies(self, sid, domains):
        self.cleared += list(domains)
        return len(domains)


@pytest.fixture
def imp(tmp_path):
    db = tmp_path / "Cookies"
    make_db(db, [(".shop.example.com", "sid", "S1", b""), ("shop.example.com", "pref", "P1", b""),
                 (".bank.example.org", "auth", "SECRET-BANK", b""), (".other.net", "x", "y", b""),
                 (".shop.example.com", "enc", "", b"v10-blob"), (".shop.example.com", "enc2", "", b"v20-blob")])
    st = Store(tmp_path / "d.db")
    sink = Sink()
    audit = Audit(st)
    decrypt = lambda blob, host: "decrypted" if blob == b"v10-blob" else None  # noqa: E731 - v20 (app-bound) cannot be decrypted
    return ProfileImporter(sink, st, audit, decrypt=decrypt), sink, db, st


def test_locate_profiles_is_probe_gated_and_never_invents_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "none"))
    assert locate_profiles(platform="win32") == []
    assert locate_profiles(platform="linux") == []
    p = tmp_path / "Google" / "Chrome" / "User Data" / "Default" / "Network"
    p.mkdir(parents=True)
    (p / "Cookies").write_text("")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    found = locate_profiles(platform="win32")
    assert found and found[0]["browser"] == "chrome" and found[0]["profile"] == "Default" and found[0]["path"].endswith("Cookies")


def test_preview_lists_names_per_requested_domain_but_never_values(imp):
    importer, _, db, _ = imp
    pv = importer.preview(str(db), ["shop.example.com"])
    assert pv["domains"]["shop.example.com"] == 4 and pv["total"] == 4
    assert "S1" not in str(pv) and "SECRET-BANK" not in str(pv)


def test_consent_must_name_specific_domains(imp):
    importer, sink, db, _ = imp
    for bad in ([], ["*"], ["com"], [""], ["a b"], "shop.example.com"):
        with pytest.raises((Validation, PolicyDenied)):
            importer.import_cookies("s1", str(db), bad)
    assert sink.added == []


def test_only_consented_domains_are_imported_and_undecryptable_ones_are_counted(imp):
    importer, sink, db, st = imp
    r = importer.import_cookies("s1", str(db), ["shop.example.com"])
    names = {c["name"] for c in sink.added}
    assert names == {"sid", "pref", "enc"} and r["imported"] == 3 and r["skipped_undecryptable"] == 1
    assert all(c["domain"].endswith("shop.example.com") for c in sink.added)
    assert not any("bank" in c["domain"] or "other" in c["domain"] for c in sink.added)  # not consented: never copied
    assert next(c for c in sink.added if c["name"] == "enc")["value"] == "decrypted"
    assert importer.imported_domains() == ["shop.example.com"] and importer.is_imported("www.shop.example.com")
    assert not importer.is_imported("bank.example.org")


def test_import_is_audited_without_values_and_wipe_removes_everything(imp):
    importer, sink, db, st = imp
    importer.import_cookies("s1", str(db), ["shop.example.com"])
    rows = " ".join(f"{r['action']} {r['target']} {r['meta']}" for r in st.conn.execute("select * from audit"))
    assert "profile.import" in rows and "S1" not in rows and "decrypted" not in rows
    out = importer.wipe("s1")
    assert out["wiped"] == ["shop.example.com"] and sink.cleared == ["shop.example.com"]
    assert importer.imported_domains() == [] and not importer.is_imported("shop.example.com")
    assert importer.wipe("s1")["wiped"] == []  # idempotent


def test_a_missing_or_non_cookie_file_is_a_clear_error(imp, tmp_path):
    importer, *_ = imp
    with pytest.raises(Validation):
        importer.import_cookies("s1", str(tmp_path / "nope"), ["shop.example.com"])
    junk = tmp_path / "junk"
    junk.write_text("not sqlite")
    with pytest.raises(Validation):
        importer.import_cookies("s1", str(junk), ["shop.example.com"])


# ---- with a real browser: cookies arrive, imported sites are never acted on without review, wipe clears -------------------
pytest.importorskip("playwright.async_api")


@pytest.fixture(scope="module")
def site():
    s = FixtureSite().start()
    yield s
    s.stop()


def test_end_to_end_import_taints_the_site_and_wipe_removes_cookies(tmp_path, site):
    m = BrowserManager(tmp_path / "b", allow_hosts=["127.0.0.1"])
    try:
        sid = m.open(site.base + "/cookie-get")["id"]
    except Exception as e:  # noqa: BLE001
        m.close_all()
        pytest.skip(f"no usable browser: {e}")
    try:
        db = tmp_path / "Cookies"
        make_db(db, [("127.0.0.1", "imported", "yes", b"")])
        st = Store(tmp_path / "d.db")
        audit = Audit(st)
        importer = ProfileImporter(m, st, audit)
        reg = ToolRegistry()
        register_browser_tools(reg, m, importer=importer)
        ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
        ex.grants.allow("127.0.0.1", "interact")
        link = lambda: next(ln.split("]")[0][1:] for ln in ex.execute("browser_snapshot", {}, Ctx()).value.text.splitlines()  # noqa: E731
                            if 'link "Contact form"' in ln)
        ex.execute("browser_open", {"url": site.base + "/"}, Ctx())
        assert ex.execute("browser_click", {"ref": link()}, Ctx()).ok  # control: a plain link click is fine before the import
        assert importer.import_cookies(sid, str(db), ["127.0.0.1"])["imported"] == 1
        m.navigate(sid, site.base + "/cookie-get")
        assert "imported=yes" in m.read(sid)["text"]
        ex.execute("browser_open", {"url": site.base + "/"}, Ctx())
        r = ex.execute("browser_click", {"ref": link()}, Ctx())
        assert r.status == "review"  # imported logins never act unreviewed
        importer.wipe(sid)
        m.navigate(sid, site.base + "/cookie-get")
        assert "imported=yes" not in m.read(sid)["text"]
    finally:
        m.close_all()


# ---- API --------------------------------------------------------------------------------------------------------------
def test_api_only_accepts_located_profile_paths_and_runs_consent_flow(imp, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import kai.browser_api as api
    from kai.errors import install_handlers
    importer, sink, db, st = imp
    monkeypatch.setattr(api, "locate_profiles", lambda: [{"browser": "chrome", "profile": "Default", "path": str(db)}])
    b = SimpleNamespace(manager=None, runs=None, gate=None, recipes=None, replayer=None, replay=None, importer=importer)
    app = FastAPI()
    install_handlers(app)
    app.include_router(api.make_browser_api(b, Audit(st)))
    c = TestClient(app)
    assert c.get("/api/browser/import/profiles").json()["profiles"][0]["profile"] == "Default"
    body = {"session_id": "s1", "path": str(db), "domains": ["shop.example.com"]}
    assert c.post("/api/browser/import/preview", json=body).json()["total"] == 4
    assert c.post("/api/browser/import", json={**body, "path": str(tmp_path / "other.sqlite")}).status_code == 400
    assert c.post("/api/browser/import", json={**body, "domains": []}).status_code in (400, 403)
    assert sink.added == []
    assert c.post("/api/browser/import", json=body).json()["imported"] == 3
    assert c.get("/api/browser/import/profiles").json()["imported"] == ["shop.example.com"]
    assert c.request("DELETE", "/api/browser/import", json={"session_id": "s1"}).json()["wiped"] == ["shop.example.com"]
