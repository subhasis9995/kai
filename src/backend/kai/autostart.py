"""Start with Windows (A-D2): a per-user HKCU Run value, toggled from Settings. Fully reversible; nothing is
enabled unless the user turns it on."""
import logging
import os
import subprocess
import sys
import winreg
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel

from .errors import ProviderDown

log = logging.getLogger("kai.autostart")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "Kai"


class WinRegistry:
    """HKCU Run key adapter (winreg)."""

    def get(self, name):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                return winreg.QueryValueEx(k, name)[0]
        except FileNotFoundError:
            return None

    def set(self, name, value):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def delete(self, name):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, name)
        except FileNotFoundError:
            pass


def default_exe():
    """The program Windows should start at login: the desktop app (Tauri passes KAI_APP_EXE) or pythonw."""
    app = os.environ.get("KAI_APP_EXE")
    if app and Path(app).exists():
        return app
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


class Autostart:
    def __init__(self, registry, audit, exe=None, args=None, name=NAME):
        self.reg, self.audit, self.name = registry, audit, name
        self.exe = exe or default_exe()
        self.args = args if args is not None else ([] if (os.environ.get("KAI_APP_EXE")) == self.exe else ["-m", "kai", "serve"])

    @property
    def command(self) -> str:
        return subprocess.list2cmdline([self.exe, *self.args])

    def status(self) -> dict:
        cur = self.reg.get(self.name)
        return {"enabled": cur is not None, "command": cur, "current": cur == self.command}

    def enable(self):
        try:
            self.reg.set(self.name, self.command)
        except Exception as e:  # noqa: BLE001 - registry permission / policy -> typed
            self.audit.record("user", "autostart.enable", self.name, "fail", "PROVIDER_DOWN")
            raise ProviderDown("Could not enable start-with-Windows.", str(e)[:100], cause=e) from e
        self.audit.record("user", "autostart.enable", self.name)
        log.info("autostart enabled")

    def disable(self):
        try:
            self.reg.delete(self.name)
        except Exception as e:  # noqa: BLE001
            self.audit.record("user", "autostart.disable", self.name, "fail", "PROVIDER_DOWN")
            raise ProviderDown("Could not disable start-with-Windows.", str(e)[:100], cause=e) from e
        self.audit.record("user", "autostart.disable", self.name)
        log.info("autostart disabled")


def make_autostart_api(autostart):
    class Flag(BaseModel):
        value: bool

    r = APIRouter()

    @r.get("/api/autostart")
    def get():
        return autostart.status()

    @r.put("/api/autostart")
    def put(f: Flag):
        (autostart.enable if f.value else autostart.disable)()
        return autostart.status()

    return r
