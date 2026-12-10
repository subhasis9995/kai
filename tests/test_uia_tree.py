"""Real UIA tree walk (PC-31, spec C-D1): stable refs, injectable backend, recorded-tree fixture.

Safety (see the task's non-negotiable rules): every test here injects `FakeUiaBackend` - a real
`RealUiaBackend`/`uiautomation` call is never made. The recorded-tree fixture (`_desktop_fakes.
notepad_fixture`) is HAND-AUTHORED, not live-captured: `uiautomation`'s real property shape
(ControlTypeName, Name, AutomationId, BoundingRectangle, IsEnabled, GetRuntimeId(), ValuePattern.Value)
was confirmed once by static introspection of the installed package (`dir()`/`inspect.signature()` on
`uiautomation.Control`/`WalkControl`/`Click`/`SendKeys` - no window was opened or touched to do this),
so the fixture is representative without needing a live, `@pytest.mark.live`-gated recording step
against a real window. No `@pytest.mark.live` test was judged necessary or was written for PC-31."""
import pytest
from tests._desktop_fakes import FakeUiaBackend, notepad_fixture

from kai.desktop.uia import DesktopManager, stable_ref
from kai.errors import NotFound, PolicyDenied
from kai.killswitch import KillSwitch


def _dm(foreground_ok=True):
    dm = DesktopManager(backend=FakeUiaBackend(notepad_fixture(), foreground_ok=foreground_ok))
    dm.grant_app("notepad.exe")
    return dm


def test_stable_ref_is_deterministic_for_the_same_runtime_id():
    rid = [42, 7, 3]
    assert stable_ref(rid) == stable_ref(list(rid))
    assert stable_ref(rid) == stable_ref((42, 7, 3))  # tuple or list: same key


def test_stable_ref_differs_for_different_runtime_ids():
    assert stable_ref([1, 2, 3]) != stable_ref([1, 2, 4])


def test_perceive_window_uses_injected_backend_not_a_hardcoded_fixture():
    dm = _dm()
    result = dm.perceive_window("Notepad")
    assert result["window"]["title"] == "Untitled - Notepad"
    assert result["vision_ready"] is True
    names = {e["name"] for e in result["elements"]}
    # every element comes from the injected recorded-tree fixture, not the old hardcoded 4-element list
    assert names == {"Untitled - Notepad", "Text Editor", "File", "Edit"}
    edit = next(e for e in result["elements"] if e["name"] == "Text Editor")
    assert edit["role"] == "EditControl"
    assert edit["automation_id"] == "15"
    assert edit["enabled"] is True


def test_perceive_window_refs_are_stable_across_repeated_calls():
    """A model's plan referencing ref="e_edit" from one perception must still resolve a moment later,
    as long as the window hasn't changed - prove it by perceiving the SAME still-open fixture twice."""
    dm = _dm()
    first = dm.perceive_window("Notepad")
    second = dm.perceive_window("Notepad")
    assert [e["ref"] for e in first["elements"]] == [e["ref"] for e in second["elements"]]


def test_list_windows_delegates_to_injected_backend():
    dm = _dm()
    windows = dm.list_windows()
    assert len(windows) == 1
    assert windows[0]["title"] == "Untitled - Notepad"
    assert "elements" not in windows[0]  # internal fixture detail never leaks through list_windows


def test_perceive_window_requires_a_grant():
    dm = DesktopManager(backend=FakeUiaBackend(notepad_fixture()))
    with pytest.raises(PolicyDenied, match="not been granted"):
        dm.perceive_window("Notepad")


def test_perceive_window_no_match_raises_not_found():
    dm = _dm()
    dm.grant_app("totally_unknown_app.exe")
    with pytest.raises(NotFound):
        dm.perceive_window("totally_unknown_app.exe")


def test_killswitch_pause_blocks_perception():
    ks = KillSwitch()
    dm = DesktopManager(backend=FakeUiaBackend(notepad_fixture()), killswitch=ks)
    dm.grant_app("notepad.exe")
    ks.pause("user")
    with pytest.raises(PolicyDenied, match="kill switch"):
        dm.list_windows()
    with pytest.raises(PolicyDenied, match="kill switch"):
        dm.perceive_window("Notepad")


def test_grant_and_revoke_app():
    dm = DesktopManager(backend=FakeUiaBackend(notepad_fixture()))
    assert dm.is_granted("notepad.exe") is False
    dm.grant_app("Notepad.EXE")
    assert dm.is_granted("notepad.exe") is True
    assert dm.granted_apps() == ["notepad"]
    dm.revoke_app("notepad.exe")
    assert dm.is_granted("notepad.exe") is False


def test_no_backend_available_degrades_honestly(monkeypatch):
    """When `uiautomation` truly is not importable, `_default_backend()` returns None (see uia.py) and
    perception must fail with a clear `NotFound`, never a lie about a fixture window existing."""
    import kai.desktop.uia as uia_mod

    monkeypatch.setattr(uia_mod, "_default_backend", lambda: None)
    dm = DesktopManager()
    dm.grant_app("notepad.exe")
    assert dm.list_windows() == []
    with pytest.raises(NotFound):
        dm.perceive_window("Notepad")
