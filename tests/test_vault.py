import sys

import pytest

from kai.errors import NotFound, Validation
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.store import Store
from kai.vault import DpapiBackend, MemoryBackend, Vault

CANARY = "S3cr3t-CANARY-9f2a"


def test_handle_roundtrip_and_scrub():
    v = Vault(MemoryBackend())
    h = v.put("bank", CANARY)
    assert h == "vault:bank" and v.has(h) and v.names() == ["bank"]
    assert v.reveal(h) == CANARY
    assert CANARY not in v.scrub(f"typed {CANARY} into field") and "***" in v.scrub(f"x {CANARY}")
    v.delete(h)
    with pytest.raises(NotFound):
        v.reveal(h)
    with pytest.raises(Validation):
        v.put("", "x")


def test_audit_never_contains_value(tmp_path):
    from kai.audit import Audit
    st = Store(tmp_path / "d.db")
    a = Audit(st)
    v = Vault(MemoryBackend(), a)
    v.put("bank", CANARY)
    v.reveal("vault:bank")
    assert CANARY not in str(a.query())


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")
def test_dpapi_backend_encrypts_on_disk(tmp_path):
    b = DpapiBackend(tmp_path / "vault.json")
    b.put("k", CANARY)
    assert CANARY not in (tmp_path / "vault.json").read_text()
    assert b.get("k") == CANARY and b.names() == ["k"]
    b.delete("k")
    assert b.get("k") is None


def test_grants_cover_subdomains_and_revoke(tmp_path):
    g = Grants(Store(tmp_path / "d.db"))
    g.allow("Example.com", "interact")
    assert g.covers("www.example.com", "interact") and not g.covers("example.org", "interact")
    assert g.for_domain("a.example.com") == {("a.example.com", "interact")}
    with pytest.raises(Validation):
        g.allow("x.com", "root")
    assert g.revoke("example.com") == 1 and not g.covers("example.com", "interact")


def test_killswitch_persists_across_restart(tmp_path):
    st = Store(tmp_path / "d.db")
    k = KillSwitch(st)
    k.check()
    k.pause("test")
    assert KillSwitch(st).paused
    with pytest.raises(Exception) as e:
        k.check()
    assert getattr(e.value, "code", "") == "POLICY_DENIED"
    k.resume()
    assert not KillSwitch(st).paused
