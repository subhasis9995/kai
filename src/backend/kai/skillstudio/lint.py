"""PSK-13: static lint of a drafted skill. Pure code, no model call. An error blocks activation; a warning is shown to the user.

Findings are structured so the revise loop can hand them back to Claude as `notes` (see `LintReport.notes`)."""
import ast
import re
from dataclasses import dataclass, field

from ..approvals import scan_injection
from ..onebrain.catalog import SKILL, Catalog
from ..skills import _cos, _matches_negative, hash_embed
from ..studio_common import SECRETS
from ..studio_common import unsafe_regex as _unsafe_regex
from ..tools_registry import Risk
from .author import Draft

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
RESERVED = frozenset({"new", "run", "try", "list", "edit", "add", "delete", "restore", "approve", "rollback", "enable", "disable", "reload",
                      "skill", "skills", "discard"})
MAX_STEPS = 1500          # the brain's playbook_for reads body[:1500]: anything later is silently ignored
MAX_EXAMPLES, MAX_TRIGGERS, MAX_PY = 8, 3, 4000
OVERLAP_AT = 0.75
CONFIRM = re.compile(r"\b(ask|confirm|confirmation|approve|approval|permission|show (?:the )?user|wait for|yes)\b", re.IGNORECASE)
ACCEPT = re.compile(r"^(calls|not_calls|output_has|judge)\s*:\s*\S.*$", re.IGNORECASE)
BANNED_MODULES = frozenset({"subprocess", "socket", "requests", "urllib", "http", "httpx", "aiohttp", "ctypes", "ftplib", "smtplib", "telnetlib",
                            "pickle", "marshal", "multiprocessing", "pty"})
BANNED_CALLS = frozenset({"eval", "exec", "compile", "__import__"})
BANNED_ATTRS = frozenset({"system", "popen", "execv", "execl", "spawnl", "spawnv", "startfile"})
PROBES = ("hello", "what is the weather today", "please help me with my work", "x", "list my files")


@dataclass
class Finding:
    level: str      # error | warning
    code: str
    message: str


@dataclass
class LintReport:
    findings: list[Finding] = field(default_factory=list)
    max_risk: str = "READ"

    def add(self, level: str, code: str, message: str) -> None:
        self.findings.append(Finding(level, code, message))

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def notes(self) -> str:
        return "\n".join(f"- [{f.level}] {f.code}: {f.message}" for f in self.findings)


def _lint_triggers(d: Draft, r: LintReport) -> None:
    if len(d.triggers) > MAX_TRIGGERS:
        r.add("error", "TOO_MANY_TRIGGERS", f"at most {MAX_TRIGGERS} triggers, got {len(d.triggers)}")
    for pat in d.triggers:
        try:
            rx = re.compile(pat, re.IGNORECASE)
        except re.error as e:
            r.add("error", "TRIGGER_INVALID", f"trigger {pat!r} is not a valid regex: {e}")
            continue
        if _unsafe_regex(pat):
            r.add("error", "TRIGGER_UNSAFE", f"trigger {pat!r} can backtrack catastrophically; rewrite it without nested repeats")
            continue
        if rx.search("") or sum(bool(rx.search(p)) for p in PROBES) >= 3:
            r.add("error", "TRIGGER_TOO_BROAD", f"trigger {pat!r} matches almost any request")


def _lint_python(src: str, r: LintReport) -> None:
    if len(src) > MAX_PY:
        r.add("error", "PY_TOO_LONG", f"python is {len(src)} characters; the limit is {MAX_PY}")
        return
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        r.add("error", "PY_SYNTAX", f"python does not parse: {e.msg} (line {e.lineno})")
        return
    bad = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            bad |= {a.name for a in n.names if a.name.split(".")[0] in BANNED_MODULES}
        elif isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] in BANNED_MODULES:
            bad.add(n.module)
        elif isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id in BANNED_CALLS:
                bad.add(f.id + "()")
            elif isinstance(f, ast.Attribute) and f.attr in BANNED_ATTRS:
                bad.add(f".{f.attr}()")
    if bad:
        r.add("error", "PY_BANNED", f"python uses things a skill may not use: {', '.join(sorted(bad))}")
    r.add("warning", "PY_SANDBOX", "this skill has code: it only ever runs inside the sandbox, and cannot be activated while the sandbox is offline")


def _lint_tools(d: Draft, catalog: Catalog, r: LintReport) -> None:
    worst = Risk.READ
    for t in d.tools:
        cap = catalog.get(t)
        if cap is None or cap.kind == SKILL:
            r.add("error", "TOOL_UNKNOWN", f"tool `{t}` does not exist")
        elif not cap.healthy:
            r.add("error", "TOOL_UNAVAILABLE", f"tool `{t}` is not available right now ({cap.reason or 'not connected'})")
        else:
            try:
                worst = max(worst, Risk[cap.risk])
            except KeyError:
                worst = max(worst, Risk.WRITE_EXTERNAL)   # an unknown risk name is treated as risky, never as safe
    r.max_risk = worst.name
    if worst >= Risk.WRITE_EXTERNAL and not CONFIRM.search(d.body):
        r.add("error", "RISKY_NO_CONFIRM", f"the skill uses a {worst.name} tool but its steps never say to ask or confirm with the user first")


def lint(d: Draft, catalog: Catalog, *, existing: dict[str, str] | None = None, editing: bool = False, teams=None) -> LintReport:
    """`existing` maps the other skills' names to their descriptions. `editing` allows the draft's own name to exist already."""
    r, existing = LintReport(), existing or {}
    if not NAME_RE.match(d.name or ""):
        r.add("error", "NAME_INVALID", f"name {d.name!r} must be 2-40 characters: lowercase letters, digits, hyphen or underscore")
    elif d.name in RESERVED:
        r.add("error", "NAME_RESERVED", f"`{d.name}` is a command word; pick another name")
    elif d.name in existing and not editing:
        r.add("error", "NAME_TAKEN", f"a skill called `{d.name}` already exists")
    if len(d.body) > MAX_STEPS:
        r.add("error", "STEPS_TOO_LONG", f"the steps are {len(d.body)} characters; only the first {MAX_STEPS} are ever read, so shorten them")
    if len(d.examples) < 2:
        r.add("error", "EXAMPLES_MISSING", "give at least 2 example phrases a user would say")
    if len(d.examples) > MAX_EXAMPLES:
        r.add("error", "TOO_MANY_EXAMPLES", f"at most {MAX_EXAMPLES} examples, got {len(d.examples)}")
    if len(d.positive) < 3 or len(d.negative) < 3:
        r.add("error", "TESTS_MISSING", "needs at least 3 positive and 3 negative test requests")
    if not d.sample_input.strip():
        r.add("error", "SAMPLE_MISSING", "needs one realistic sample request for the trial run")
    if not d.acceptance:
        r.add("error", "ACCEPTANCE_MISSING", "needs at least one acceptance check for the trial run")
    for a in d.acceptance:
        if not ACCEPT.match(a.strip()):
            r.add("error", "ACCEPTANCE_BAD", f"acceptance check {a!r} must look like calls:<tool>, not_calls:<tool>, output_has:<text> or judge:<criterion>")
        elif a.strip().lower().startswith(("calls:", "not_calls:")):
            tool = a.split(":", 1)[1].strip()
            if (c := catalog.get(tool)) is None or c.kind == SKILL:
                r.add("error", "ACCEPTANCE_TOOL", f"acceptance check names `{tool}`, which is not a tool")
    _lint_tools(d, catalog, r)
    if d.team and teams is not None and d.team not in teams:   # PTM-54: a skill that runs as a team must name a playbook that exists
        r.add("error", "TEAM_UNKNOWN", f"team `{d.team}` is not a team playbook here (known: {', '.join(sorted(teams)) or 'none'})")
    _lint_triggers(d, r)
    if d.negative_phrases and any(_matches_negative(p, d.negative_phrases) for p in [*d.examples, *d.positive]):
        r.add("error", "NEGATIVE_BLOCKS_OWN", "a negative phrase appears in the skill's own examples or positive tests, so it would block itself")
    blob = "\n".join([d.to_skill_md(), *d.acceptance, *d.positive, *d.negative, d.sample_input])
    if scan_injection(blob):
        r.add("error", "INJECTION", "the text contains an instruction-override or shell-pipe pattern")
    if SECRETS.search(blob):
        r.add("error", "SECRET", "the text contains something that looks like a key, token or password")
    mine = hash_embed(d.description)
    for name, desc in sorted(existing.items()):
        if name != d.name and _cos(mine, hash_embed(desc)) >= OVERLAP_AT:
            r.add("warning", "OVERLAP", f"very similar to your skill `{name}`; consider changing that one instead")
    if d.python:
        _lint_python(d.python, r)
    return r
