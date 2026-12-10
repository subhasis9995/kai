"""Where things live, for a source checkout AND the packaged (PyInstaller) app.

* resource_root(): read-only files shipped with the app (prompts/, skills/ defaults, ui/dist).
* app_home():      the user's app folder (.env, skills). KAI_HOME wins.
* state_dir():     runtime state (database, logs, models, documents, workspace, inbox, lessons). In a source checkout
                   it is the hidden `<repo>/.kai/` so the repo root stays clean; a relocated/packaged app keeps it flat in its home.
"""
import os
import shutil
import stat
import sys
from pathlib import Path


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_root() -> Path:
    if frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[3]  # <repo>/src/backend/kai/paths.py -> <repo>


def prompts_dir() -> Path:
    """Read-only prompt files. Source checkout: src/ai/prompts. Packaged app: flat `prompts/` in the bundle."""
    return resource_root() / ("prompts" if frozen() else "src/ai/prompts")


def ui_dist_dir() -> Path:
    """The built React app. Source checkout: src/ui/dist. Packaged app: flat `ui/dist` in the bundle."""
    return resource_root() / ("ui/dist" if frozen() else "src/ui/dist")


def skills_dir(home) -> Path:
    """Skills folder of an app home. A source checkout keeps them in src/ai/skills; any other home (packaged or relocated) uses `<home>/skills`."""
    home = Path(home)
    if not frozen() and home.resolve() == resource_root().resolve():
        return home / "src" / "ai" / "skills"
    return home / "skills"


def agents_dir(home) -> Path:
    """PTM-31: saved agent roles (AGENT.md folders), laid out like skills."""
    home = Path(home)
    if not frozen() and home.resolve() == resource_root().resolve():
        return home / "src" / "ai" / "agents"
    return home / "agents"


def teams_dir(home) -> Path:
    """PTM-31: team playbooks (TEAM.md folders)."""
    home = Path(home)
    if not frozen() and home.resolve() == resource_root().resolve():
        return home / "src" / "ai" / "teams"
    return home / "teams"


def app_home() -> Path:
    v = os.environ.get("KAI_HOME")
    return Path(v) if v else resource_root()


STATE_FOLDERS = ("data", "documents", "workspace", "inbox", "lessons", "models", "runtime")


def state_dir(home) -> Path:
    home = Path(home)
    if not frozen() and home.resolve() == resource_root().resolve():
        return home / ".kai"
    return home


def _force_rmtree(path: Path) -> None:
    """rmtree that also removes read-only files (git objects in a workspace repo on Windows)."""
    def clear(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onexc=clear)


def _move(src: Path, dst: Path) -> None:
    try:
        os.rename(src, dst)
    except OSError:  # locked / read-only entries: copy, verify by completing the copy, then clear the source
        shutil.copytree(src, dst)
        _force_rmtree(src)


def migrate_legacy(home) -> list[str]:
    """Source checkout only: move the old top-level state folders into `.kai/`. Never overwrites; returns what moved."""
    home, state = Path(home), state_dir(home)
    if state == home:
        return []
    moved = []
    for name in STATE_FOLDERS:
        src, dst = home / name, state / name
        if src.is_dir() and not dst.exists():
            state.mkdir(exist_ok=True)
            _move(src, dst)
            moved.append(name)
    return moved


def seed_home(home: Path) -> list[str]:
    """First run of a packaged app: create the data folders and copy the default skills. Never overwrites user files."""
    home = Path(home)
    made = []
    for d in ("data", "lessons", "models"):
        (state_dir(home) / d).mkdir(parents=True, exist_ok=True)
    (home / "skills").mkdir(parents=True, exist_ok=True)
    src = resource_root() / "skills"
    if src.is_dir() and src.resolve() != (home / "skills").resolve():
        for skill in src.iterdir():
            dst = home / "skills" / skill.name
            if skill.is_dir() and not dst.exists():
                shutil.copytree(skill, dst)
                made.append(skill.name)
    for folder in ("agents", "teams"):   # PTM-31: the shipped agent roles and team playbooks, same rule as skills (never overwrites)
        src = resource_root() / folder
        if src.is_dir() and src.resolve() != (home / folder).resolve():
            (home / folder).mkdir(parents=True, exist_ok=True)
            for item in src.iterdir():
                dst = home / folder / item.name
                if dst.exists():
                    continue
                if item.is_dir():
                    shutil.copytree(item, dst)
                else:   # the licence notice that travels with the build roles
                    shutil.copy2(item, dst)
                made.append(f"{folder}/{item.name}")
    return made
