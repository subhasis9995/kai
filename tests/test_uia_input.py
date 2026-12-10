"""Real input (PC-32, spec C-D2): SendInput-equivalent click/type/key + SetForegroundWindow focus,
post-action verification, NeedsUser when focus cannot be taken.

Safety: every test injects `FakeUiaBackend` (see `tests/_desktop_fakes.py`) - no real `SendInput`,
`SetForegroundWindow` or window is ever touched. No `@pytest.mark.live` test was written for PC-32:
`_to_sendkeys`/`_escape_literal` are pure string functions verifiable without any window at all, and
`DesktopManager`'s own verification logic only needs a fake that can report "did this ref's snapshot
change", which does not require a real backend either."""
import pytest
from tests._desktop_fakes import FakeUiaBackend, notepad_fixture

from kai.desktop.uia import DesktopManager, _escape_literal, _to_sendkeys
from kai.errors import NeedsUser, PolicyDenied


def _dm(foreground_ok=True, **kw):
    dm = DesktopManager(backend=FakeUiaBackend(notepad_fixture(), foreground_ok=foreground_ok, **kw))
    dm.grant_app("notepad.exe")
    return dm


def test_focus_window_success_sets_controlling_and_target():
    dm = _dm()
    res = dm.focus_window("notepad.exe")
    assert res == {"focused": "Untitled - Notepad", "controlling": True}
    assert dm.controlling is True
    assert dm.current_target == "notepad.exe"
    assert dm.backend.foreground_hwnd == 1001


def test_focus_window_failure_raises_needs_user_not_a_lie():
    """Windows can silently refuse SetForegroundWindow from a background process; when that happens the
    manager must raise NeedsUser rather than reporting `controlling: True` for a window it never got."""
    dm = _dm(foreground_ok=False)
    with pytest.raises(NeedsUser):
        dm.focus_window("notepad.exe")
    assert dm.controlling is False


def test_click_requires_focus_first():
    dm = _dm()
    with pytest.raises(PolicyDenied, match="focus"):
        dm.click(10, 10)


def test_click_calls_backend_with_coordinates():
    dm = _dm()
    dm.focus_window("notepad.exe")
    res = dm.click(200, 300, ref="e_file")
    assert dm.backend.clicks == [(200, 300)]
    assert res["ok"] is True
    assert res["verified"] == "unchanged"  # nothing mutated the fixture: honestly reported as unchanged


def test_click_verification_reports_change_when_the_element_actually_changed():
    def on_click(backend, x, y):
        for w in backend.windows:
            for e in w["elements"]:
                if e["ref"] == "e_file":
                    e["enabled"] = False  # simulate the click having some observable effect

    dm = _dm(on_click=on_click)
    dm.focus_window("notepad.exe")
    res = dm.click(10, 10, ref="e_file")
    assert res["verified"] == "changed"


def test_click_without_ref_cannot_be_verified():
    dm = _dm()
    dm.focus_window("notepad.exe")
    res = dm.click(10, 10)
    assert res["verified"] is None  # honest: no ref means nothing to re-check


def test_type_text_requires_focus_first():
    dm = _dm()
    with pytest.raises(PolicyDenied, match="focus"):
        dm.type_text("hello")


def test_type_text_verifies_value_appears_in_the_target_element():
    def on_send_text(backend, text):
        for w in backend.windows:
            for e in w["elements"]:
                if e["ref"] == "e_edit":
                    e["value"] = text

    dm = _dm(on_send_text=on_send_text)
    dm.focus_window("notepad.exe")
    res = dm.type_text("Hello world", ref="e_edit")
    assert dm.backend.typed == ["Hello world"]
    assert res["verified"] is True


def test_type_text_not_verified_when_value_never_changes():
    dm = _dm()
    dm.focus_window("notepad.exe")
    res = dm.type_text("Hello world", ref="e_edit")
    assert res["verified"] is False


def test_send_key_requires_focus_and_is_honestly_unverifiable():
    dm = _dm()
    dm.focus_window("notepad.exe")
    res = dm.send_key("Enter")
    assert dm.backend.keys == ["Enter"]
    assert res["verified"] is None  # a hotkey's effect is app-specific: never overclaim verification


def test_killswitch_pause_blocks_actions():
    dm = _dm()
    dm.focus_window("notepad.exe")
    dm.ks = __import__("kai.killswitch", fromlist=["KillSwitch"]).KillSwitch()
    dm.ks.pause("user")
    with pytest.raises(PolicyDenied, match="kill switch"):
        dm.click(1, 1)
    with pytest.raises(PolicyDenied, match="kill switch"):
        dm.type_text("x")
    with pytest.raises(PolicyDenied, match="kill switch"):
        dm.send_key("Enter")


# ---- pure string-translation helpers (no window involved at all) ----

def test_to_sendkeys_named_key():
    assert _to_sendkeys("Enter") == "{Enter}"


def test_to_sendkeys_with_modifier():
    assert _to_sendkeys("Ctrl+S") == "^s"


def test_to_sendkeys_function_key():
    assert _to_sendkeys("F5") == "{F5}"


def test_escape_literal_braces():
    assert _escape_literal("a{b}c") == "a{{}b{}}c"
