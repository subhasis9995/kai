import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAT = re.compile(r"AIza[0-9A-Za-z_\-]{30,}|sk-ant-[0-9A-Za-z_\-]{20,}")
SKIP = {".venv", ".git", "__pycache__", ".pytest_cache", ".env", "data"}

def test_no_keys_in_repo():
    for p in ROOT.rglob("*"):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP) and p.suffix in {".py", ".md", ".toml", ".json", ".example", ".txt"}:
            assert not PAT.search(p.read_text(encoding="utf-8", errors="ignore")), p

def test_env_is_gitignored():
    assert ".env" in (ROOT / ".gitignore").read_text().splitlines()
