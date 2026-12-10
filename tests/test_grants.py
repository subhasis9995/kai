"""Persisted per-app desktop grants (PC-34, spec C-D4): `DesktopGrants` survives a restart, unlike the
old in-memory `set()` seeded with notepad.exe/calc.exe. Also covers `DesktopManager` wired to a
persisted store instead of its in-memory fallback."""
import pytest
from tests._desktop_fakes import FakeUiaBackend, notepad_fixture

from kai.desktop.grants import DesktopGrants, norm_app
from kai.desktop.uia import DesktopManager
from kai.errors import Validation
from kai.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "store.db"))


def test_norm_app_strips_exe_and_case():
    assert norm_app("Notepad.EXE") == "notepad"
    assert norm_app("  Calc.exe ") == "calc"
    assert norm_app("") == ""


def test_allow_and_is_granted(store):
    g = DesktopGrants(store)
    assert g.is_granted("notepad.exe") is False
    g.allow("notepad.exe")
    assert g.is_granted("notepad.exe") is True
    assert g.is_granted("NOTEPAD") is True  # normalized both ways


def test_allow_bad_app_name_is_validation_error(store):
    g = DesktopGrants(store)
    with pytest.raises(Validation):
        g.allow("")


def test_revoke_removes_grant_and_reports_count(store):
    g = DesktopGrants(store)
    g.allow("notepad.exe")
    assert g.revoke("notepad.exe") == 1
    assert g.is_granted("notepad.exe") is False
    assert g.revoke("notepad.exe") == 0  # already gone: honest zero, not an error


def test_list_returns_all_grants_sorted(store):
    g = DesktopGrants(store)
    g.allow("calc.exe")
    g.allow("notepad.exe")
    apps = [r["app"] for r in g.list()]
    assert apps == ["calc", "notepad"]


def test_grants_survive_a_fresh_instance_over_the_same_store(store):
    """The whole point of PC-34: a grant must outlive the process, unlike the old in-memory `set()`."""
    DesktopGrants(store).allow("notepad.exe")
    reopened = DesktopGrants(store)
    assert reopened.is_granted("notepad.exe") is True


def test_audit_records_allow_and_revoke(store):
    events = []
    g = DesktopGrants(store, audit=type("A", (), {"record": staticmethod(lambda *a, **k: events.append((a, k)))})())
    g.allow("notepad.exe")
    g.revoke("notepad.exe")
    actions = [a[1] for a, k in events]
    assert "desktop_grant.allow" in actions
    assert "desktop_grant.revoke" in actions


def test_desktop_manager_wired_to_persisted_grants_survives_a_new_manager_instance(store):
    grants = DesktopGrants(store)
    dm1 = DesktopManager(backend=FakeUiaBackend(notepad_fixture()), grants=grants)
    dm1.grant_app("notepad.exe")

    # a brand new DesktopManager over the SAME grants object (simulating a restart) still sees it
    dm2 = DesktopManager(backend=FakeUiaBackend(notepad_fixture()), grants=DesktopGrants(store))
    assert dm2.is_granted("notepad.exe") is True
    assert dm2.granted_apps() == ["notepad"]


def test_desktop_manager_without_a_store_falls_back_to_in_memory_grants():
    """No store passed (e.g. a lightweight unit test of DesktopManager itself): grants still work for
    the lifetime of that one instance, they just don't survive a restart."""
    dm = DesktopManager(backend=FakeUiaBackend(notepad_fixture()))
    assert dm.grants is None
    dm.grant_app("notepad.exe")
    assert dm.is_granted("notepad.exe") is True
