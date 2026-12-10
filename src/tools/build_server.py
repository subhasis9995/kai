"""Build the Python backend into a self-contained folder for the Tauri app (PyInstaller, onedir).

    .venv\\Scripts\\python tools\\build_server.py      # -> build/server/kai-server/kai-server.exe

Bundled read-only: prompts/, default skills/, ui/dist (build the UI first: `pnpm build` in ui/). NOT bundled: models,
user data, .env (those live in the user's app home). Heavy optional stacks that the app never imports at runtime are excluded.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build" / "server"
SEP = ";" if sys.platform == "win32" else ":"
EXCLUDES = ["google.adk", "google.genai", "litellm", "webview", "pystray", "PIL", "tkinter", "pytest", "matplotlib", "IPython", "notebook", "scipy", "pandas"]


def main() -> int:
    if not (ROOT / "src" / "ui" / "dist" / "index.html").exists():
        print("ui/dist missing: run `pnpm build` in ui/ first", file=sys.stderr)
        return 2
    shutil.rmtree(OUT, ignore_errors=True)
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--name", "kai-server",
        "--distpath", str(OUT), "--workpath", str(OUT / "work"), "--specpath", str(OUT / "work"),
        "--paths", str(ROOT / "src" / "backend"),
        "--add-data", f"{ROOT / 'src' / 'ai' / 'prompts'}{SEP}prompts",
        "--add-data", f"{ROOT / 'src' / 'ai' / 'skills'}{SEP}skills",
        "--add-data", f"{ROOT / 'src' / 'ai' / 'agents'}{SEP}agents",
        "--add-data", f"{ROOT / 'src' / 'ai' / 'teams'}{SEP}teams",
        "--add-data", f"{ROOT / 'src' / 'ui' / 'dist'}{SEP}ui/dist",
        "--collect-submodules", "uvicorn", "--collect-submodules", "ddgs", "--collect-submodules", "kai",
        "--collect-data", "tzdata", "--collect-all", "faster_whisper", "--collect-all", "ctranslate2", "--collect-all", "onnxruntime",
        "--collect-all", "av", "--collect-all", "tokenizers", "--copy-metadata", "faster_whisper",
        "--hidden-import", "multipart", "--hidden-import", "python_multipart",
        "--console",
    ]
    for m in EXCLUDES:
        cmd += ["--exclude-module", m]
    cmd.append(str(ROOT / "src" / "tools" / "server_entry.py"))
    print(" ".join(cmd[:8]), "...")
    r = subprocess.run(cmd, cwd=ROOT)
    exe = OUT / "kai-server" / "kai-server.exe"
    if r.returncode == 0 and exe.exists():
        size = sum(f.stat().st_size for f in exe.parent.rglob("*") if f.is_file()) / 1e6
        print(f"OK {exe} ({size:.0f} MB)")
        return 0
    return r.returncode or 1


if __name__ == "__main__":
    sys.exit(main())
