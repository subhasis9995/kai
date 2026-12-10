"""Private Python runtime for the AppContainer sandbox.

An AppContainer can only read folders whose ACL names its SID. Rather than change the ACLs of the user's own Python
install, the minimal runtime (interpreter, DLLs, stdlib; no tcl, tests or site-packages) is copied once into our
data folder (~25 MB) and only that copy is shared with the container."""
import json
import logging
import shutil
import sys
from pathlib import Path

log = logging.getLogger("kai.sandbox.runtime")
TOP_FILES = ("python.exe", "python{}{}.dll".format(*sys.version_info[:2]), f"python{sys.version_info[0]}.dll",
             "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt")
SKIP_LIB = {"test", "tests", "idlelib", "turtledemo", "site-packages", "tkinter", "ensurepip", "lib2to3", "__pycache__",
            "turtle.py", "pydoc_data"}


def base_prefix() -> Path:
    return Path(getattr(sys, "_base_executable", sys.executable)).parent


def _copy_tree(src: Path, dst: Path, skip=frozenset()):
    for p in src.iterdir():
        if p.name in skip or p.suffix == ".pyc":
            continue
        d = dst / p.name
        if p.is_dir():
            d.mkdir(exist_ok=True)
            _copy_tree(p, d, skip)
        else:
            shutil.copy2(p, d)


def ensure_python_runtime(dest: Path) -> Path:
    """Return the path of the private python.exe, (re)creating the copy when the source interpreter changed."""
    dest = Path(dest)
    src = base_prefix()
    marker = dest / ".runtime.json"
    stamp = {"src": str(src), "version": sys.version, "layout": 1}
    try:
        if marker.exists() and json.loads(marker.read_text()) == stamp and (dest / "python.exe").exists():
            return dest / "python.exe"
    except (OSError, ValueError):
        pass
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    for f in TOP_FILES:
        if (src / f).exists():
            shutil.copy2(src / f, dest / f)
    for sub in ("DLLs",):
        if (src / sub).is_dir():
            (dest / sub).mkdir(exist_ok=True)
            _copy_tree(src / sub, dest / sub)
    (dest / "Lib").mkdir(exist_ok=True)
    _copy_tree(src / "Lib", dest / "Lib", SKIP_LIB)
    marker.write_text(json.dumps(stamp))
    log.info("sandbox python runtime copied to %s", dest)
    return dest / "python.exe"
