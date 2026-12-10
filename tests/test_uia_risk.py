"""Desktop risk classification + credential typing (PC-33, spec C-D3).

Safety: every test injects `FakeUiaBackend` - no real desktop is ever touched."""
import pytest
from tests._desktop_fakes import FakeUiaBackend, notepad_fixture

from kai.desktop.uia import (
    DesktopManager,
    classify_desktop_click,
    is_credential_field,
    register_desktop_tools,
)
from kai.errors import Validation
from kai.executor import Executor
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, ToolRegistry
from kai.vault import MemoryBackend, Vault


def _fixture_with(extra_elements):
    fx = notepad_fixture()
    fx[0]["elements"] = fx[0]["elements"] + extra_elements
    return fx


def _dm(elements=()):
    dm = DesktopManager(backend=FakeUiaBackend(_fixture_with(list(elements))))
    dm.grant_app("notepad.exe")
    return dm


# ---- classify_desktop_click (pure function) ----

def test_classify_click_financial():
    win = {"title": "Checkout - Store"}
    elem = {"name": "Pay now"}
    assert classify_desktop_click(win, elem) == Risk.FINANCIAL


def test_classify_click_destructive():
    win = {"title": "File Manager"}
    elem = {"name": "Delete file"}
    assert classify_desktop_click(win, elem) == Risk.DESTRUCTIVE


def test_classify_click_external():
    win = {"title": "Mail"}
    elem = {"name": "Send"}
    assert classify_desktop_click(win, elem) == Risk.WRITE_EXTERNAL


def test_classify_click_local_default():
    win = {"title": "Notepad"}
    elem = {"name": "OK"}
    assert classify_desktop_click(win, elem) == Risk.WRITE_LOCAL


def test_is_credential_field_by_name():
    assert is_credential_field({"name": "Password", "role": "EditControl"}) is True
    assert is_credential_field({"name": "Username", "role": "EditControl"}) is False


def test_is_credential_field_by_role():
    assert is_credential_field({"name": "", "role": "PasswordEditControl"}) is True


# ---- dynamic risk_fn wiring through the registry (mirrors browser/tools.py's pattern) ----

def test_desktop_click_risk_is_dynamic_per_call():
    dm = _dm([{"ref": "e_delete", "role": "ButtonControl", "name": "Delete account", "automation_id": "",
               "rect": [0, 0, 10, 10], "enabled": True, "value": ""}])
    dm.focus_window("notepad.exe")
    reg = ToolRegistry()
    register_desktop_tools(reg, dm)
    tool = reg.get("desktop_click")
    assert tool.risk == Risk.WRITE_LOCAL  # declared floor
    effective = tool.effective({"x": 1, "y": 1, "ref": "e_delete"})
    assert effective.risk == Risk.DESTRUCTIVE
    # an ordinary button on the same window is still classified as local
    ordinary = tool.effective({"x": 1, "y": 1, "ref": "e_file"})
    assert ordinary.risk == Risk.WRITE_LOCAL


def test_desktop_type_risk_escalates_to_credential_for_password_field():
    dm = _dm([{"ref": "e_pw", "role": "EditControl", "name": "Password", "automation_id": "",
               "rect": [0, 0, 10, 10], "enabled": True, "value": ""}])
    dm.focus_window("notepad.exe")
    reg = ToolRegistry()
    register_desktop_tools(reg, dm)
    tool = reg.get("desktop_type")
    eff = tool.effective({"text": "hunter2", "ref": "e_pw"})
    assert eff.risk == Risk.CREDENTIAL
    ordinary = tool.effective({"text": "hello", "ref": "e_edit"})
    assert ordinary.risk == Risk.WRITE_LOCAL


# ---- CREDENTIAL typing through the vault (never through the model as plain text) ----

def test_type_secret_reveals_from_vault_and_types_the_real_value():
    vault = Vault(MemoryBackend())
    handle = vault.put("notepad_pw", "hunter2")
    dm = _dm()
    dm.focus_window("notepad.exe")
    res = dm.type_secret(handle, vault, ref="e_edit")
    assert dm.backend.typed == ["hunter2"]  # the backend receives the real secret to actually type it
    assert res == {"action": "type_secret", "ref": "e_edit", "clear": False, "ok": True}
    assert "hunter2" not in str(res)  # the plaintext never rides back in the tool's own result


def test_type_secret_without_vault_configured_is_a_validation_error():
    dm = _dm()
    dm.focus_window("notepad.exe")
    with pytest.raises(Validation):
        dm.type_secret("vault:whatever", None)


def test_registered_type_secret_tool_is_credential_risk_and_never_registers_without_a_probe_change():
    reg = ToolRegistry()
    dm = _dm()
    register_desktop_tools(reg, dm)
    tool = reg.get("desktop_type_secret")
    assert tool.risk == Risk.CREDENTIAL


# ---- capability-probe gating (C-T3 / ADR-008 D5), now covering all six desktop tools ----

_ALL_DESKTOP_TOOLS = ("desktop_perceive", "desktop_focus", "desktop_click", "desktop_type",
                      "desktop_type_secret", "desktop_key")


def test_register_desktop_tools_respects_failing_probe():
    reg = ToolRegistry()
    dm = _dm()
    register_desktop_tools(reg, dm, probe=lambda: False)
    for name in _ALL_DESKTOP_TOOLS:
        assert not reg.has(name)
        assert name in reg.degraded()


def test_register_desktop_tools_with_passing_probe_registers_all_six():
    reg = ToolRegistry()
    dm = _dm()
    register_desktop_tools(reg, dm, probe=lambda: True)
    for name in _ALL_DESKTOP_TOOLS:
        assert reg.has(name)
    assert reg.degraded() == {}


# ---- full executor wiring (policy + review + receipts), mirroring the pre-PC-31 integration test ----

def test_desktop_actions_execute_through_the_full_executor_stack(tmp_path):
    store = Store(str(tmp_path / "store.db"))
    reviews, receipts = Reviews(store), Receipts(store)
    reg = ToolRegistry()
    dm = _dm([{"ref": "e_delete_btn", "role": "ButtonControl", "name": "Delete all", "automation_id": "",
              "rect": [0, 0, 10, 10], "enabled": True, "value": ""}])
    register_desktop_tools(reg, dm)
    executor = Executor(reg, reviews, receipts)
    ctx = Ctx(actor="agent:llm", user_text="Open Notepad")

    res_focus = executor.execute("desktop_focus", {"target": "notepad.exe"}, ctx=ctx)
    assert res_focus.status == "ok"
    assert dm.controlling is True

    res_click = executor.execute("desktop_click", {"x": 200, "y": 300, "ref": "e_file"}, ctx=ctx)
    assert res_click.status == "ok"  # an ordinary "File" menu item stays WRITE_LOCAL -> allowed

    res_type = executor.execute("desktop_type", {"text": "Hello world from Kai!"}, ctx=ctx)
    assert res_type.status == "ok"

    res_key = executor.execute("desktop_key", {"key": "Enter"}, ctx=ctx)
    assert res_key.status == "ok"

    # a destructive-looking button escalates to review instead of silently executing
    res_destructive = executor.execute("desktop_click", {"x": 1, "y": 1, "ref": "e_delete_btn"}, ctx=ctx)
    assert res_destructive.status == "review"
