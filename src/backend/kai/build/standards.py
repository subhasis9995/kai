"""Engineering standards every built app must meet (SPEC-build BD-S1..S4).

Three layers, because instructions alone are advisory: the rules are in every prompt (`RULES`), they are written into the project's own
`CLAUDE.md` so every run in that folder reads them (`bootstrap.write_rules`), and `check` verifies the result with plain file inspection
so the verify phase can send a fix run for what is still wrong. Nothing here calls a model."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

MAX_LINES, MAX_TEST_LINES = 300, 500
MAX_FINDINGS = 40
START, END = "<!-- kai-build-standards:start -->", "<!-- kai-build-standards:end -->"

RULES = (
    "Engineering standards (mandatory, they are checked after the build):\n"
    "- Structured, readable code: small modules with one job each, clear names, no source file over 300 lines (tests 500), no copy-paste.\n"
    "- Document the code: a module docstring/header comment, a docstring (Javadoc for Java) on every public class and function, and comments "
    "for anything non-obvious.\n"
    "- Standard project setup per stack: Python uses pyproject.toml (or requirements.txt) and a src/ or package layout; Java uses Maven "
    "(pom.xml, src/main/java, src/test/java); Node uses package.json. Add a .gitignore for the stack.\n"
    "- Configuration and secrets come from environment variables: read them from a .env file (Python: python-dotenv; Java: environment "
    "variables or a config file read from the environment), commit a .env.example listing every variable with a safe placeholder, put .env "
    "in .gitignore, and never hard-code keys, passwords or tokens.\n"
    "- A README.md in plain Markdown with these headings: Overview, Setup (prerequisites and install), Configuration (every .env variable), "
    "Usage (how to run, with an example), Tests (how to run them), and Project structure.\n"
    "- Write tests for new behaviour and keep them passing.\n"
)
RULES_SHORT = RULES

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "target", "build", "dist", "__pycache__", ".idea", ".vscode", "_bmad", "_bmad-output",
             ".claude", ".kai", ".pytest_cache", ".mypy_cache", ".ruff_cache", "out", "bin", "obj", ".gradle", ".next", "coverage", "site-packages"}
SOURCE_EXT = {".py", ".java", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".c", ".cpp", ".h", ".cs", ".kt", ".rb", ".php", ".sh"}
SKIP_NAME = re.compile(r"(\.min\.|\.generated\.|\.lock$|-lock\.|_pb2|\.d\.ts$)")
ENV_USE = re.compile(r"os\.environ|os\.getenv|getenv\(|dotenv|System\.getenv|process\.env|os\.Getenv|std::env")
SECRET = re.compile(r"""(?i)\b(api[_-]?key|secret|passw(?:or)?d|token)\b\s*[:=]\s*["'][^"'\s]{8,}["']""")
SECRET_OK = re.compile(r"(?i)(example|changeme|placeholder|your[_-]|<|xxx|\.\.\.|os\.environ|getenv|dummy|test)")
README_NEEDS = (
    ("Overview", r"overview|about|description|introduction|what is"),
    ("Setup", r"setup|install|getting started|prerequisite|requirements"),
    ("Usage", r"usage|run|how to use|quick ?start"),
)


def _files(root: Path) -> list[Path]:
    return [p for p in sorted(root.rglob("*")) if p.is_file() and not any(part in SKIP_DIRS for part in p.relative_to(root).parts[:-1])]


def _rel(root: Path, p: Path) -> str:
    return p.relative_to(root).as_posix()


def _finding(rule: str, path: str, message: str) -> dict[str, str]:
    return {"rule": rule, "path": path, "message": message}


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf8", errors="replace")
    except OSError:
        return ""


def _is_test(rel: str) -> bool:
    low = rel.lower()
    return "/tests/" in f"/{low}" or "/test/" in f"/{low}" or "/__tests__/" in f"/{low}" or re.search(r"(^|/)(test_[^/]*|[^/]*_test\.[a-z]+|[^/]*\.(test|spec)\.[a-z]+|[^/]*Test\.java)$", low) is not None


def _python_docs(rel: str, text: str) -> list[dict[str, str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    out = []
    if len(text.splitlines()) > 30 and not ast.get_docstring(tree):
        out.append(_finding("docs", rel, f"{rel} has no module docstring"))
    missing = [n.name for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
               and not n.name.startswith("_") and not ast.get_docstring(n)]
    if missing:
        out.append(_finding("docs", rel, f"{rel}: public {'/'.join(missing[:5])} has no docstring"))
    return out


def _readme(root: Path, files: list[Path], uses_env: bool) -> list[dict[str, str]]:
    readme = next((p for p in files if p.parent == root and p.name.lower() in ("readme.md", "readme")), None)
    if readme is None:
        return [_finding("readme", "README.md", "README.md is missing")]
    text = _read(readme)
    heads = " ".join(re.findall(r"(?m)^#{1,4}\s+(.+)$", text)).lower()
    out = [_finding("readme", readme.name, f"README has no {name} section (add a heading about it)") for name, pat in README_NEEDS if not re.search(pat, heads)]
    if len(text.strip()) < 300:
        out.append(_finding("readme", readme.name, "README is too short to help a newcomer (explain what it is, how to set it up and run it)"))
    if uses_env and not re.search(r"configur|environment|\.env", heads + " " + text.lower()):
        out.append(_finding("readme", readme.name, "README does not explain the Configuration (.env variables)"))
    return out


def check(workspace: str | Path) -> list[dict[str, str]]:
    """Findings against the standards: `{rule, path, message}` each. Empty for a missing folder or one with no source code."""
    root = Path(workspace)
    if not root.is_dir():
        return []
    files = _files(root)
    src = [p for p in files if p.suffix in SOURCE_EXT and not SKIP_NAME.search(p.name)]
    if not src:
        return []
    out: list[dict[str, str]] = []
    exts = {p.suffix for p in src}
    texts = {p: _read(p) for p in src}
    uses_env = any(ENV_USE.search(t) for t in texts.values())
    for p, t in texts.items():
        rel, n = _rel(root, p), len(t.splitlines())
        limit = MAX_TEST_LINES if _is_test(rel) else MAX_LINES
        if n > limit:
            out.append(_finding("file-size", rel, f"{rel} has {n} lines (limit {limit}); split it into smaller modules"))
        if p.suffix == ".py" and not _is_test(rel):
            out += _python_docs(rel, t)
        if p.suffix == ".java" and re.search(r"public\s+(class|interface|enum|record)", t) and "/**" not in t and not _is_test(rel):
            out.append(_finding("docs", rel, f"{rel} has no Javadoc on its public type"))
        for line in t.splitlines():
            if SECRET.search(line) and not SECRET_OK.search(line):
                out.append(_finding("secrets", rel, f"{rel} seems to hard-code a secret; read it from the environment"))
                break
    names = {p.name for p in files if p.parent == root}
    if ".py" in exts and not names & {"pyproject.toml", "requirements.txt", "setup.py", "Pipfile"}:
        out.append(_finding("stack", "pyproject.toml", "Python project has no pyproject.toml or requirements.txt"))
    if ".java" in exts and not names & {"pom.xml", "build.gradle", "build.gradle.kts"}:
        out.append(_finding("stack", "pom.xml", "Java project has no pom.xml (use Maven with src/main/java and src/test/java)"))
    if exts & {".js", ".jsx", ".ts", ".tsx"} and "package.json" not in names:
        out.append(_finding("stack", "package.json", "JavaScript/TypeScript project has no package.json"))
    gi = next((p for p in files if p.parent == root and p.name == ".gitignore"), None)
    if gi is None:
        out.append(_finding("gitignore", ".gitignore", ".gitignore is missing"))
    gi_text = _read(gi) if gi else ""
    env_ignored = bool(re.search(r"(?m)^\s*/?\.env(\*|\b)", gi_text))
    if (uses_env or ".env" in names) and gi is not None and not env_ignored:
        out.append(_finding("env", ".gitignore", ".env is not in .gitignore"))
    if uses_env and not names & {".env.example", ".env.sample", ".env.template"}:
        out.append(_finding("env", ".env.example", "the code reads environment variables but there is no .env.example listing them"))
    out += _readme(root, files, uses_env)
    return out[:MAX_FINDINGS]


def render_report(found: list[dict[str, Any]]) -> str:
    if not found:
        return "# Standards check\n\nThe project meets the engineering standards: file size, documentation, project setup, `.env` handling and README.\n"
    lines = ["# Standards check", "", f"{len(found)} finding(s) against the engineering standards:", ""]
    lines += [f"- **{f['rule']}** `{f['path']}`: {f['message']}" for f in found]
    return "\n".join([*lines, ""])


def findings_text(found: list[dict[str, Any]]) -> str:
    return "\n".join(f"- [{f['rule']}] {f['message']}" for f in found)


def rules_block() -> str:
    return f"{START}\n## Engineering standards (added by Kai Build)\n\n{RULES}{END}\n"


def write_rules(ws: str | Path) -> None:
    """Put the standards into the project's own CLAUDE.md (a managed block; the rest of the file is kept), so every run in that folder reads them."""
    target = Path(ws) / "CLAUDE.md"
    block = rules_block()
    text = target.read_text(encoding="utf8") if target.is_file() else ""
    if START in text and END in text:
        head, rest = text.split(START, 1)
        text = head + block.rstrip("\n") + rest.split(END, 1)[1]
    else:
        text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block
    target.write_text(text, encoding="utf8")
