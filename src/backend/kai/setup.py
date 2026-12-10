"""One-command setup for a fresh checkout (PSU-01..): `src/tools/setup.ps1` / `src/tools/setup.sh` call this.

Standard library only at import time, because it runs BEFORE `uv sync` has installed Kai's dependencies.
Flow: detect what is present -> show a numbered plan -> ask y/n for every step up front (`--yes` accepts all,
`--dry-run` only prints) -> run the confirmed steps -> summary with the exact command to start Kai.
Safe to re-run: present things are skipped, `.env` and `.kai/` data are never overwritten, nothing is deleted.
A step that fails never stops the others. Every command is printed before it runs; secrets are never printed.
"""
from __future__ import annotations

import getpass
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

ROOTS_KEY = "delegate.roots"                      # same allowlist as kai.delegate / kai.build.tools
# Keep in step with kai.config.Config (tests/test_setup.py asserts it).
DEFAULT_LOCAL_MODEL, DEFAULT_EMBED_MODEL = "qwen3:4b-instruct", "nomic-embed-text"
BIG_MODEL = "qwen3:8b"
MODEL_SIZES = {DEFAULT_LOCAL_MODEL: "~2.5 GB", DEFAULT_EMBED_MODEL: "~0.3 GB", BIG_MODEL: "~5.2 GB"}
OPTIONAL_KEYS = ("GOOGLE_API_KEY", "TELEGRAM_BOT_TOKEN")
DROP_FROM_ENV = ("KAI_HOME=",)      # machine-specific path in the example file

DONE, PRESENT, SKIPPED, FAILED, INFO = "done", "present", "skipped", "failed", "info"


# ----------------------------------------------------------------------------- environment (injectable)
def _run(cmd: list[str], cwd: str | None = None, quiet: bool = False, timeout: int | None = None) -> tuple[int, str]:
    exe = shutil.which(cmd[0])
    if exe is None:
        return 127, f"{cmd[0]}: not found"
    try:
        if quiet:
            p = subprocess.run([exe, *cmd[1:]], cwd=cwd, capture_output=True, text=True, timeout=timeout)
            return p.returncode, (p.stdout + p.stderr).strip()
        return subprocess.run([exe, *cmd[1:]], cwd=cwd, timeout=timeout).returncode, ""
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def _net_ok() -> bool:
    try:
        socket.create_connection(("registry.npmjs.org", 443), timeout=4).close()
        return True
    except OSError:
        return False


def refresh_path() -> None:
    """Windows: pick up PATH changes made by an installer in this same run (no new shell needed)."""
    if sys.platform != "win32":
        return
    try:
        import winreg  # noqa: PLC0415 - Windows only
        parts = []
        for hive, sub in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            with winreg.OpenKey(hive, sub) as k:
                parts.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        os.environ["PATH"] = os.pathsep.join(parts + [os.environ.get("PATH", "")])
    except OSError:
        pass


@dataclass
class Env:
    root: Path
    platform: str = sys.platform
    which: Callable[[str], str | None] = shutil.which
    run: Callable[..., tuple[int, str]] = _run
    net_ok: Callable[[], bool] = _net_ok
    prompt: Callable[[str], str] = input
    secret: Callable[[str], str] = getpass.getpass
    out: Callable[[str], None] = print
    home: Path = field(default_factory=Path.home)
    interactive: bool = True
    dev: bool = False
    models: str = "small"                         # small | big
    reminders: list[str] = field(default_factory=list)

    @property
    def win(self) -> bool:
        return self.platform == "win32"

    @property
    def venv_python(self) -> Path:
        return self.root / ".venv" / ("Scripts/python.exe" if self.win else "bin/python")

    @property
    def db_path(self) -> Path:
        return self.root / ".kai" / "data" / "kai.db"

    @property
    def projects_dir(self) -> Path:
        return self.root / ".kai" / "projects"


# ----------------------------------------------------------------------------- pure helpers
def read_env_values(path: Path) -> dict[str, str]:
    vals: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip("\"'")
    return vals


def model_names(env: Env) -> list[str]:
    vals = read_env_values(env.root / ".env")
    names = [vals.get("LOCAL_MODEL") or DEFAULT_LOCAL_MODEL, vals.get("EMBED_MODEL") or DEFAULT_EMBED_MODEL]
    if env.models == "big":
        names.append(BIG_MODEL)
    return names


def models_present(listing: str, wanted: list[str]) -> list[str]:
    """Names from `wanted` that `ollama list` does not show (`name` alone means `name:latest`)."""
    have = {ln.split()[0] for ln in listing.splitlines()[1:] if ln.strip()}
    return [m for m in wanted if m not in have and (":" in m or f"{m}:latest" not in have)]


def create_env_file(root: Path, secrets: dict[str, str] | None = None) -> bool:
    """Create `.env` from `.env.example` only when missing. Returns True if it wrote the file; never overwrites."""
    target = root / ".env"
    if target.exists():
        return False
    example = root / ".env.example"
    lines = example.read_text(encoding="utf-8").splitlines() if example.exists() else []
    out = []
    for ln in lines:
        if ln.startswith(DROP_FROM_ENV):
            continue
        key = ln.split("=", 1)[0]
        out.append(f"{key}={secrets[key]}" if secrets and secrets.get(key) and "=" in ln else ln)
    target.write_text("\n".join(out) + "\n", encoding="utf-8")
    return True


def read_roots(db: Path) -> list[str]:
    """Read the `delegate.roots` setting without importing Kai (read-only)."""
    if not db.exists():
        return []
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            row = con.execute("select value from setting where key=?", (ROOTS_KEY,)).fetchone()
        finally:
            con.close()
        return list(json.loads(row[0]) or []) if row else []
    except (sqlite3.Error, ValueError):
        return []


def register_roots(db: Path, folder: Path) -> bool:
    """Through Kai's own Store: add `folder` to `delegate.roots` when the list is empty. Returns True if it changed."""
    from kai.store import Store  # noqa: PLC0415 - needs Kai's dependencies, which exist only after `uv sync`
    folder.mkdir(parents=True, exist_ok=True)
    db.parent.mkdir(parents=True, exist_ok=True)
    st = Store(db)
    if st.get_setting(ROOTS_KEY, []):
        return False
    st.set_setting(ROOTS_KEY, [str(folder)])
    return True


def pkg_install(env: Env, winget: str, brew: str, apt: str) -> list[list[str]]:
    if env.win:
        return [["winget", "install", "-e", "--id", winget, "--accept-package-agreements", "--accept-source-agreements"]]
    if env.platform == "darwin":
        return [["brew", "install", brew]]
    return [["sudo", "apt-get", "install", "-y", apt]]


# ----------------------------------------------------------------------------- steps
@dataclass
class Step:
    id: str
    title: str
    detect: Callable[[Env], bool]                       # True = already satisfied
    commands: Callable[[Env], list[list[str]]] = lambda env: []   # noqa: E731 - shown in the plan, run in order
    needs: tuple[str, ...] = ()                         # step ids that must be present/done first
    network: bool = False
    default_yes: bool = True
    note: str = ""
    run: Callable[[Env], str] | None = None             # custom action instead of commands (returns a message)
    cwd: str = ""                                       # relative to the repo root
    optional_info: bool = False                         # never installed by us, only reported
    after_install: Callable[[Env], None] | None = None


def _which(*names: str) -> Callable[[Env], bool]:
    return lambda env: any(env.which(n) for n in names)


def _ollama_present(env: Env) -> bool:
    if env.which("ollama"):
        return True
    local = os.environ.get("LOCALAPPDATA")
    return bool(env.win and local and (Path(local) / "Programs" / "Ollama" / "ollama.exe").exists())


def _models_missing(env: Env) -> list[str]:
    rc, listing = env.run(["ollama", "list"], quiet=True, timeout=20)
    return model_names(env) if rc != 0 else models_present(listing, model_names(env))


def _deps_ok(env: Env) -> bool:
    py = env.venv_python
    return py.exists() and env.run([str(py), "-c", "import fastapi, uvicorn, kai"], quiet=True, timeout=60)[0] == 0


def _pull_models(env: Env) -> str:
    missing = _models_missing(env)
    for m in missing:
        env.out(f"    $ ollama pull {m}  ({MODEL_SIZES.get(m, 'size varies')})")
        rc, _ = env.run(["ollama", "pull", m])
        if rc != 0:
            raise RuntimeError(f"`ollama pull {m}` failed. Is Ollama running? Open the Ollama app or run `ollama serve`, then re-run setup.")
    return "pulled " + ", ".join(missing)


def _bmad_check(env: Env) -> str:
    gaps = [n for n in ("git", "uv", "npx") if not env.which(n)]
    if gaps:
        raise RuntimeError("BMAD's ticket scripts and installer need: " + ", ".join(gaps))
    rc, out = env.run(["npx", "--version"], quiet=True, timeout=60)
    if rc != 0:
        raise RuntimeError(f"`npx --version` failed: {out[:200]}")
    rc, ver = env.run(["npm", "view", "bmad-method", "version"], quiet=True, timeout=90)
    if rc != 0:
        raise RuntimeError("npm could not reach the registry for `bmad-method` (network or proxy). /build will retry on first use.")
    skills = sorted(p.name for p in (env.home / ".claude" / "skills").glob("bmad*")) if (env.home / ".claude" / "skills").exists() else []
    extra = f"; global BMAD skills found ({len(skills)})" if skills else "; Kai installs BMAD into each project on its first /build"
    return f"npx works, bmad-method {ver.splitlines()[-1] if ver else '?'} reachable{extra}"


def _env_step(env: Env) -> str:
    secrets: dict[str, str] = {}
    if env.interactive:
        env.out("    Optional keys: press Enter to skip. Input is hidden and never printed.")
        for key in OPTIONAL_KEYS:
            v = env.secret(f"    {key}: ").strip()
            if v:
                secrets[key] = v
    create_env_file(env.root, secrets)
    return f"created .env from .env.example ({len(secrets)} optional key(s) set)"


def _roots_step(env: Env) -> str:
    env.projects_dir.mkdir(parents=True, exist_ok=True)
    rc, out = env.run([str(env.venv_python), "-m", "kai.setup", "register-roots", str(env.projects_dir)], quiet=True, timeout=120)
    if rc != 0:
        raise RuntimeError("could not register the folder through Kai's Store: " + out[-300:])
    return f"{env.projects_dir} is an allowed build folder (delegate.roots)"


def _doctor_step(env: Env) -> str:
    rc, _ = env.run([str(env.venv_python), "-m", "kai.setup", "doctor"], timeout=180)
    if rc != 0:
        raise RuntimeError("doctor reported problems (see above)")
    return "self-check passed"


def _claude_installed(env: Env) -> None:
    env.reminders.append("Log in to Claude Code yourself: run `claude`, then `/login` (setup never logs in for you).")


def build_steps(env: Env) -> list[Step]:
    node_cmds = lambda e: pkg_install(e, "OpenJS.NodeJS.LTS", "node", "nodejs npm")  # noqa: E731
    return [
        Step("git", "Git", _which("git"), lambda e: pkg_install(e, "Git.Git", "git", "git"), network=True),
        Step("uv", "uv (Python tool manager)", _which("uv"),
             lambda e: pkg_install(e, "astral-sh.uv", "uv", "") if e.win or e.platform == "darwin"
             else [["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"]], network=True,
             note="Linux: runs the official installer from https://astral.sh/uv/install.sh"),
        Step("deps", "Python environment (.venv) with `uv sync`", _deps_ok,
             lambda e: [["uv", "sync", *(["--extra", "dev"] if e.dev else [])]], needs=("uv",), network=True),
        Step("node", "Node.js LTS (node, npm, npx)", _which("node", "npx"), node_cmds, network=True),
        Step("pnpm", "pnpm", _which("pnpm"), lambda e: [["npm", "install", "-g", "pnpm"]], needs=("node",), network=True),
        Step("ui-install", "UI packages (`pnpm install` in src/ui/)", lambda e: (e.root / "src" / "ui" / "node_modules").exists(),
             lambda e: [["pnpm", "install", "--frozen-lockfile"]], needs=("pnpm",), network=True, cwd="src/ui"),
        Step("ui-build", "UI production build (`pnpm build` in src/ui/)", lambda e: (e.root / "src" / "ui" / "dist" / "index.html").exists(),
             lambda e: [["pnpm", "build"]], needs=("ui-install",), cwd="src/ui"),
        Step("claude", "Claude Code CLI (H1 tier)", lambda e: bool(e.which(read_env_values(e.root / ".env").get("CLAUDE_BIN") or "claude")),
             lambda e: [["npm", "install", "-g", "@anthropic-ai/claude-code"]], needs=("node",), network=True, after_install=_claude_installed,
             note="official npm package; you log in afterwards"),
        Step("ollama", "Ollama (local L tier)", _ollama_present,
             lambda e: pkg_install(e, "Ollama.Ollama", "ollama", "") if e.win or e.platform == "darwin"
             else [["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"]], network=True,
             note="Linux: runs the official installer from https://ollama.com/install.sh"),
        Step("models", "Local models", lambda e: not _models_missing(e), lambda e: [["ollama", "pull", m] for m in _models_missing(e)],
             needs=("ollama",), network=True, run=_pull_models),
        Step("gemini", "Gemini CLI (optional H2 tier)", _which("gemini"), note="optional; install later with `npm install -g @google/gemini-cli`",
             optional_info=True),
        Step("bmad", "BMAD readiness (npx, git, uv, registry reachable)", lambda e: False, network=True, run=_bmad_check,
             note="check only; nothing is installed"),
        Step("env", ".env from .env.example", lambda e: (e.root / ".env").exists(), run=_env_step,
             note="never overwrites an existing .env"),
        Step("roots", "Allowed build folder (.kai/projects) for /build", lambda e: bool(read_roots(e.db_path)), needs=("deps",), run=_roots_step,
             note="registers it as delegate.roots through Kai's Store"),
        Step("doctor", "Self-check (imports Kai, opens the store, lists tools)", lambda e: False, needs=("deps",), run=_doctor_step),
    ]


# ----------------------------------------------------------------------------- plan / confirm / execute
def detect(steps: list[Step], env: Env) -> dict[str, bool]:
    return {s.id: bool(s.detect(env)) for s in steps}


def describe(step: Step, env: Env) -> str:
    cmds = " && ".join(" ".join(c) for c in step.commands(env))
    return f"{step.title}" + (f"  ->  {cmds}" if cmds else "") + (f"  [{step.note}]" if step.note else "")


def decide(steps: list[Step], present: dict[str, bool], env: Env, yes: bool, dry_run: bool) -> dict[str, bool]:
    """Ask once per step that has work to do. Present and info-only steps are never asked. Dry run asks nothing."""
    out: dict[str, bool] = {}
    for i, s in enumerate(steps, 1):
        if present[s.id] or s.optional_info:
            continue
        if yes or dry_run:
            out[s.id] = True
            continue
        hint = "Y/n" if s.default_yes else "y/N"
        a = env.prompt(f"[{i}] {s.title}: do it? [{hint}] ").strip().lower()
        out[s.id] = a.startswith("y") or (a == "" and s.default_yes)
        if out[s.id] and s.id == "models" and env.models != "big":
            b = env.prompt(f"    also pull the bigger {BIG_MODEL} ({MODEL_SIZES[BIG_MODEL]})? [y/N] ").strip().lower()
            env.models = "big" if b.startswith("y") else env.models
    return out


def print_plan(steps: list[Step], present: dict[str, bool], env: Env) -> None:
    env.out("\nKai setup - what I found:\n")
    for i, s in enumerate(steps, 1):
        mark = "ok  " if present[s.id] else ("opt " if s.optional_info else "TODO")
        env.out(f"  [{i:2}] {mark} {describe(s, env)}" if not present[s.id] else f"  [{i:2}] {mark} {s.title}")
    sizes = [f"{m} {MODEL_SIZES.get(m, '')}".strip() for m in model_names(env)]
    env.out(f"\n  Local models Kai expects: {', '.join(sizes)}\n")


def execute(steps: list[Step], present: dict[str, bool], chosen: dict[str, bool], env: Env) -> dict[str, tuple[str, str]]:
    results: dict[str, tuple[str, str]] = {}
    online = None
    for s in steps:
        if present[s.id]:
            results[s.id] = (PRESENT, "already there")
            continue
        if s.optional_info:
            results[s.id] = (INFO, s.note)
            continue
        if not chosen.get(s.id):
            results[s.id] = (SKIPPED, "declined")
            continue
        blocked = [d for d in s.needs if results.get(d, (FAILED,))[0] not in (PRESENT, DONE)]
        if blocked:
            results[s.id] = (SKIPPED, "needs " + ", ".join(blocked))
            continue
        if s.network:
            online = env.net_ok() if online is None else online
            if not online:
                results[s.id] = (SKIPPED, "no network; re-run when online")
                continue
        env.out(f"\n== {s.title}")
        try:
            msg = s.run(env) if s.run else _run_commands(s, env)
            results[s.id] = (DONE, msg)
            if s.after_install:
                s.after_install(env)
            if s.commands(env) and not s.run:
                refresh_path()
                if not s.detect(env):
                    env.out("   installed, but not on PATH yet in this window; open a new terminal if a later step complains")
        except Exception as e:  # a failing step never stops the others
            results[s.id] = (FAILED, str(e))
            env.out(f"   FAILED: {e}")
    return results


def _run_commands(s: Step, env: Env) -> str:
    cwd = str(env.root / s.cwd) if s.cwd else str(env.root)
    for cmd in s.commands(env):
        env.out("   $ " + " ".join(cmd))
        if not env.which(cmd[0]):
            raise RuntimeError(f"`{cmd[0]}` is not available" + (" (install winget / App Installer from the Microsoft Store)" if cmd[0] == "winget" else ""))
        rc, _ = env.run(cmd, cwd=cwd)
        if rc != 0:
            hint = " If this needed administrator rights, re-run setup from an elevated PowerShell." if cmd[0] in ("winget", "sudo") else ""
            raise RuntimeError(f"`{' '.join(cmd)}` exited {rc}.{hint}")
    return "ok"


def summary(steps: list[Step], results: dict[str, tuple[str, str]], env: Env) -> int:
    env.out("\n================ Summary ================")
    for label, kinds in (("Succeeded", (DONE,)), ("Already present", (PRESENT,)), ("Skipped", (SKIPPED,)), ("Failed", (FAILED,)), ("Optional", (INFO,))):
        rows = [(s.title, results[s.id][1]) for s in steps if results.get(s.id, ("",))[0] in kinds]
        if rows:
            env.out(f"{label}:")
            for t, m in rows:
                env.out(f"  - {t}" + (f": {m}" if m and m != "already there" else ""))
    for r in env.reminders:
        env.out(f"Reminder: {r}")
    py = r".venv\Scripts\python" if env.win else ".venv/bin/python"
    env.out(f"\nNext: start Ollama if it is not running, then run:\n    {py} -m kai serve\nand open http://127.0.0.1:8787/app")
    failed = any(v[0] == FAILED for v in results.values())
    if failed:
        env.out("Fix the failures above and re-run setup; finished steps are skipped.")
    return 1 if failed else 0


# ----------------------------------------------------------------------------- doctor (no model calls, no spend)
def doctor(env: Env) -> int:
    bad = 0
    env.out("Tools:")
    for n in ("claude", "node", "npx", "uv", "git", "ollama", "gemini"):
        ok = bool(env.which(n)) or (n == "ollama" and _ollama_present(env))
        env.out(f"  [{'ok' if ok else 'MISSING' if n != 'gemini' else 'optional'}] {n}")
        bad += (not ok) and n != "gemini"
    try:
        from kai.store import Store  # noqa: PLC0415 - needs Kai's dependencies
        Store(env.db_path).get_setting(ROOTS_KEY, [])
        env.out("  [ok] kai imports and the store opens")
    except Exception as e:
        env.out(f"  [FAIL] store: {e}")
        bad += 1
    roots = read_roots(env.db_path)
    env.out(f"  [{'ok' if roots else 'WARN'}] build folders (delegate.roots): {roots or 'none - /build will refuse to start'}")
    host = read_env_values(env.root / ".env").get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    try:
        with urllib.request.urlopen(f"{host}/api/tags", timeout=3) as r:
            have = {m["name"] for m in json.load(r).get("models", [])}
        miss = [m for m in model_names(env) if m not in have and f"{m}:latest" not in have]
        env.out(f"  [{'ok' if not miss else 'WARN'}] Ollama reachable" + (f"; missing models: {', '.join(miss)}" if miss else ""))
    except (OSError, ValueError):
        env.out("  [WARN] Ollama not reachable (start the app or `ollama serve`)")
    return 1 if bad else 0


# ----------------------------------------------------------------------------- entry
def main(argv: list[str] | None = None, env: Env | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(__file__).resolve().parents[3]
    if argv[:1] == ["register-roots"] and len(argv) == 2:
        print("registered" if register_roots(root / ".kai" / "data" / "kai.db", Path(argv[1])) else "unchanged")
        return 0
    env = env or Env(root=root)
    if argv[:1] == ["doctor"]:
        return doctor(env)
    yes, dry = "--yes" in argv or "-y" in argv, "--dry-run" in argv
    env.dev = "--dev" in argv
    if "--models" in argv:
        env.models = "big" if argv[argv.index("--models") + 1:][:1] == ["big"] else "small"
    env.interactive = not yes and sys.stdin.isatty()
    if not yes and not dry and not sys.stdin.isatty():
        print("No terminal to ask questions in: use --yes to accept every step or --dry-run to only print the plan.")
        return 2
    steps = build_steps(env)
    present = detect(steps, env)
    print_plan(steps, present, env)
    chosen = decide(steps, present, env, yes, dry)
    if dry:
        todo = [s.title for s in steps if chosen.get(s.id)]
        env.out("Dry run: nothing was changed." + (f" Would run {len(todo)} step(s)." if todo else " Everything is already in place."))
        return 0
    if not any(chosen.values()):
        env.out("Nothing to do.")
    results = execute(steps, present, chosen, env)
    return summary(steps, results, env)


if __name__ == "__main__":
    sys.exit(main())
