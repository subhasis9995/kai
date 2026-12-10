"""Secret vault (A-T7). Secrets are stored by name and referenced by handle ("vault:<name>").

The LLM, logs, audit and receipts only ever see handles. Handlers call `reveal()` at execution time.
Backends: Windows DPAPI (no extra dependency), `keyring` if installed, memory (tests). `scrub()` removes any
stored secret value from text before it can reach a log, prompt or receipt (defence in depth)."""
import base64
import ctypes
import json
import logging
import os
import sys
import threading
from ctypes import wintypes
from pathlib import Path

from .errors import NotFound, Validation

log = logging.getLogger("kai.vault")
PREFIX = "vault:"


class MemoryBackend:
    def __init__(self):
        self.d: dict[str, str] = {}

    def put(self, k, v):
        self.d[k] = v

    def get(self, k):
        return self.d.get(k)

    def delete(self, k):
        self.d.pop(k, None)

    def names(self):
        return sorted(self.d)


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32, k32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    src = _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char)))
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    args = (ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)) if protect else \
           (ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out))
    if not fn(*args):
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        k32.LocalFree(out.pbData)


class DpapiBackend:
    """Values encrypted with the Windows user's DPAPI key, stored in a JSON file (only this user can decrypt)."""

    def __init__(self, path):
        if sys.platform != "win32":
            raise OSError("DPAPI needs Windows")
        self.path = Path(path)
        self._lock = threading.RLock()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def _save(self, d):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, self.path)

    def put(self, k, v):
        with self._lock:
            d = self._load()
            d[k] = base64.b64encode(_dpapi(v.encode(), True)).decode()
            self._save(d)

    def get(self, k):
        with self._lock:
            v = self._load().get(k)
        return None if v is None else _dpapi(base64.b64decode(v), False).decode()

    def delete(self, k):
        with self._lock:
            d = self._load()
            d.pop(k, None)
            self._save(d)

    def names(self):
        with self._lock:
            return sorted(self._load())


class KeyringBackend:
    SERVICE = "kai"

    def __init__(self):
        import keyring  # noqa: PLC0415 - optional dependency
        self.kr = keyring

    def put(self, k, v):
        self.kr.set_password(self.SERVICE, k, v)
        idx = set(self.names()) | {k}
        self.kr.set_password(self.SERVICE, "__index__", json.dumps(sorted(idx)))

    def get(self, k):
        return self.kr.get_password(self.SERVICE, k)

    def delete(self, k):
        try:
            self.kr.delete_password(self.SERVICE, k)
        except Exception:  # noqa: BLE001 - keyring raises backend-specific errors when missing
            log.debug("vault delete of missing key")
        self.kr.set_password(self.SERVICE, "__index__", json.dumps([n for n in self.names() if n != k]))

    def names(self):
        raw = self.kr.get_password(self.SERVICE, "__index__")
        return json.loads(raw) if raw else []


def default_backend(path):
    if sys.platform == "win32":
        return DpapiBackend(path)
    try:
        return KeyringBackend()
    except ImportError:
        log.warning("no secure vault backend available; secrets kept in memory only")
        return MemoryBackend()


class Vault:
    def __init__(self, backend=None, audit=None):
        self.b = backend or MemoryBackend()
        self.audit = audit

    @staticmethod
    def handle(name: str) -> str:
        return PREFIX + name

    @staticmethod
    def _name(h: str) -> str:
        return h[len(PREFIX):] if h.startswith(PREFIX) else h

    def put(self, name: str, value: str) -> str:
        if not name or not value:
            raise Validation("vault name and value are required")
        self.b.put(name, value)   # DPAPI / keyring / memory
        self._audit("vault.put", name)
        return self.handle(name)

    def has(self, h: str) -> bool:
        """Blocking backend read (tiny); from async code prefer `await aio.run_blocking(vault.has, h)`."""
        return self.b.get(self._name(h)) is not None

    def reveal(self, h: str) -> str:
        """Only tool handlers at execution time may call this. Never pass the result to a prompt/log."""
        v = self.b.get(self._name(h))
        if v is None:
            raise NotFound(f"no such secret: {h}")
        self._audit("vault.reveal", self._name(h))
        return v

    def delete(self, h: str):
        self.b.delete(self._name(h))
        self._audit("vault.delete", self._name(h))

    def names(self) -> list[str]:
        return self.b.names()

    def scrub(self, text) -> str:
        text = str(text)
        for n in self.b.names():
            v = self.b.get(n)
            if v and len(v) >= 4 and v in text:
                text = text.replace(v, "***")
        return text

    def _audit(self, action, name):
        if self.audit:
            self.audit.record("system", action, name)

