"""Host command classifier (PCH-01a, ADR-021): how risky is a PowerShell command before it runs on the user's real PC?

The verdict feeds the policy engine through `Tool.risk_fn`, so the usual rules apply:
- READ         only looks (Get-*, systeminfo, nvidia-smi ...) -> runs straight away
- WRITE_LOCAL  creates or changes files inside the allowed folders, or harmless upkeep (flush DNS) -> runs on normal autonomy
- DESTRUCTIVE  deletes, kills, changes services/registry/installs, touches anything outside the allowed folders, or is not
               understood -> always a review card showing the exact command
- denied       wipes disks, deletes system or profile roots, turns off the antivirus/firewall -> refused with the reason

Unknown is cautious (DESTRUCTIVE = asked, never silently blocked). This is a guard for honest mistakes by a model, not a
sandbox: the review card is the real safety, and the classifier decides when to show it."""
from __future__ import annotations

import ntpath
import re
from dataclasses import dataclass, field

from ..tools_registry import Risk

# --------------------------------------------------------------------------- tables
DENY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bformat-volume\b|\bclear-disk\b|\binitialize-disk\b|\bremove-partition\b|\bdiskpart\b", "wipes or repartitions a disk"),
    (r"(?:^|[;|&\n]\s*)format(?:\.com|\.exe)?\s+[a-z]:", "formats a drive"),
    (r"\bvssadmin\b.*\bdelete\b|\bwmic\b.*\bshadowcopy\b.*\bdelete\b", "deletes system restore points"),
    (r"\bbcdedit\b.*\b(?:/delete|/set)\b", "changes the boot configuration"),
    (r"\bcipher\b.*\s/w\b", "wipes free disk space"),
    (r"\bset-mppreference\b.*-disable|\badd-mppreference\b.*-exclusion", "turns off or weakens the antivirus"),
    (r"\bnetsh\b.*firewall\b.*\bstate\s+off\b|\bset-netfirewallprofile\b.*-enabled\s+\$?(?:false|0)\b", "turns off the firewall"),
    (r"\bcmdkey\b|\bvaultcmd\b|login data|\\\.ssh\\|\bid_rsa\b", "reads or changes stored credentials"),
)

READ_NAMES = frozenset("""
dir ls gci gc cat type tree where where.exe findstr echo cd sl chdir pushd popd set-location push-location pop-location
systeminfo hostname whoami tasklist netstat ping nslookup tracert pathping driverquery ver getmac arp route-print
foreach % ? select sort measure ft fl fw gm gps ps gsv gwmi gcim gp gi gl pwd history h
new-object start-sleep sleep exit return if else elseif for while do until switch try catch finally param function filter
break continue trap begin process end in
""".split())
WRITE_NAMES = frozenset("""
new-item ni mkdir md set-content add-content ac out-file tee-object tee copy-item cp copy cpi move-item mv move mi
rename-item ren rni compress-archive expand-archive clear-dnsclientcache start-process start saps
invoke-webrequest iwr curl wget invoke-restmethod irm set-clipboard
""".split())
DESTRUCTIVE_NAMES = frozenset("""
remove-item rm del erase rd rmdir ri clear-recyclebin clear-content clc clear-item cli stop-process kill spps
stop-service start-service restart-service set-service new-service remove-service suspend-service resume-service
restart-computer stop-computer shutdown logoff set-itemproperty sp new-itemproperty remove-itemproperty rp
reg regedit set-executionpolicy winget choco scoop msiexec install-module install-package uninstall-package netsh sc
sc.exe schtasks register-scheduledtask unregister-scheduledtask bcdedit invoke-expression iex invoke-command icm
invoke-item ii takeown icacls cleanmgr powercfg set-date set-timezone set-acl
""".split())
READ_VERBS = frozenset("get test measure select format sort where group compare find resolve convertto convertfrom join split "
                       "foreach read show out write import wait".split())
READ_OUT = frozenset({"out-string", "out-host", "out-null", "out-default", "write-output", "write-host", "write-verbose",
                      "write-warning", "write-error", "write-information", "import-csv", "read-host"})
NATIVE_WITH_SWITCHES = {   # exe -> (read-only switch pattern, local-write switch pattern); anything else is DESTRUCTIVE
    "ipconfig": (r"^(?:/all|/displaydns)?$", r"^/(?:flushdns|registerdns)$"),
    "nvidia-smi": (r"^(?:(?:-q|--query\S*|--format\S*|-L|--list-gpus|-i\s*\d+|--id\S*|-d\s*\w+|\s)*)$", None),
    "wmic": (r".*\b(?:get|list)\b.*", None),
    "git": (r"^(?:status|log|diff|show|branch|remote|config\s+--get)\b.*", None),
}
VERSION_ARGS = re.compile(r"^\s*(?:--version|-version|-v|-V|version)\s*$")
DANGER_STATIC = re.compile(r"^(?:delete\w*|kill|remove\w*|move\w*|copy\w*|write\w*|create\w*|append\w*|start|setvalue|"
                           r"setenvironmentvariable|deletesubkey\w*|encrypt|decrypt|replace)$", re.I)
DANGER_METHOD = re.compile(r"\.(?:delete|kill|invokeverb\w*|movehere|copyhere|deletesubkey\w*|setvalue|writeall\w*|appendall\w*)\s*\(",
                           re.I)
ADMIN_HINT = frozenset({"clear-dnsclientcache", "restart-service", "stop-service", "start-service", "set-service",
                        "set-executionpolicy", "netsh", "powercfg", "bcdedit", "schtasks"})
PATHISH = re.compile(r"^(?:[a-z]:|\\\\|~|\$env:|\$home\b|\$pwd\b|\.{1,2}[\\/])|[\\/]", re.I)
_STR = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"`]|`.)*\"")
_SPLIT = re.compile(r"&&|\|\||[;\n|{}()]")
_ASSIGN = re.compile(r"^\$[\w:]+(?:\[[^\]]*\])?\s*[+\-*/]?=(?!=)\s*")
_REDIRECT = re.compile(r"(?:^|[^\w\-])(?:\d|\*)?>>?\s*(\S+)")
_PLACE = re.compile(r"\x00(\d+)\x00")


@dataclass
class Verdict:
    risk: Risk = Risk.READ
    denied: str = ""                       # non-empty: never run this, and why
    reasons: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    admin_hint: bool = False               # probably needs an elevated (administrator) shell

    def raise_to(self, r: Risk, why: str) -> None:
        if r > self.risk:
            self.risk = r
        self.reasons.append(why)


# --------------------------------------------------------------------------- paths
def _env_map(home: str) -> dict[str, str]:
    local = ntpath.join(home, "AppData", "Local")
    return {"$env:userprofile": home, "$home": home, "~": home, "$env:temp": ntpath.join(local, "Temp"),
            "$env:tmp": ntpath.join(local, "Temp"), "$env:localappdata": local,
            "$env:appdata": ntpath.join(home, "AppData", "Roaming"), "$env:homepath": home}


def expand_path(token: str, home: str, cwd: str) -> str | None:
    """A path-looking argument as a normalised absolute Windows path; None when it depends on a variable we cannot know."""
    t = token.strip().strip("'\"")
    low = t.lower()
    for k, v in sorted(_env_map(home).items(), key=lambda kv: -len(kv[0])):
        if low == k or low.startswith(k + "\\") or low.startswith(k + "/"):
            t = v + t[len(k):]
            break
    else:
        if t.startswith("$"):
            return None
    if re.match(r"^[a-z]+:\\?", t, re.I) and not re.match(r"^[a-z]:", t, re.I):
        return None   # a PowerShell drive such as HKCU:\ or Env:\ - not a file path
    if not ntpath.isabs(t):
        t = ntpath.join(cwd, t)
    return ntpath.normpath(t)


def _inside(path: str, root: str) -> bool:
    p, r = ntpath.normcase(path).rstrip("\\"), ntpath.normcase(ntpath.normpath(root)).rstrip("\\")
    return p == r or p.startswith(r + "\\")


def protected(path: str, home: str) -> bool:
    """Roots and system folders that must never be removed wholesale."""
    p = ntpath.normcase(path).rstrip("\\")
    if re.fullmatch(r"[a-z]:", p):
        return True
    drive = p[:2]
    exact = {ntpath.normcase(ntpath.normpath(home)).rstrip("\\"), drive + "\\users", drive + "\\programdata"}
    if p in exact:
        return True
    return any(_inside(path, drive + sub) for sub in ("\\windows", "\\program files", "\\program files (x86)"))


# --------------------------------------------------------------------------- classify
def _tokens(seg: str, strings: list[str]) -> list[str]:
    return [_PLACE.sub(lambda m: strings[int(m.group(1))], t) for t in seg.split()]


def _name_risk(name: str, args: str, raw_args: str) -> tuple[Risk | None, str]:
    """Risk from the command word alone (None = not decided here)."""
    if name in NATIVE_WITH_SWITCHES:
        read_pat, write_pat = NATIVE_WITH_SWITCHES[name]
        a = raw_args.strip()
        if re.fullmatch(read_pat, a, re.I):
            return Risk.READ, f"{name} {a}".strip() + " only reads"
        if write_pat and re.fullmatch(write_pat, a, re.I):
            return Risk.WRITE_LOCAL, f"{name} {a} changes local state"
        return Risk.DESTRUCTIVE, f"{name} {a} changes the system"
    if name == "start-process" or name in ("start", "saps"):
        if re.search(r"-verb\s+runas\b", args, re.I):
            return Risk.DESTRUCTIVE, "starts a program as administrator"
        return Risk.WRITE_LOCAL, "starts a program"
    if name in READ_NAMES or name in READ_OUT:
        return Risk.READ, f"{name} only reads"
    if name in WRITE_NAMES:
        return Risk.WRITE_LOCAL, f"{name} writes files or local state"
    if name in DESTRUCTIVE_NAMES:
        return Risk.DESTRUCTIVE, f"{name} deletes or changes the system"
    if VERSION_ARGS.match(raw_args or "") and raw_args.strip():
        return Risk.READ, f"{name} version check"
    if re.fullmatch(r"[a-z]+-[a-z0-9]+", name):
        verb = name.split("-", 1)[0]
        if name.startswith("out-file") or name.startswith("write-") and name not in READ_OUT:
            return Risk.WRITE_LOCAL, f"{name} writes"
        if verb in READ_VERBS:
            return Risk.READ, f"{name} only reads"
        return Risk.DESTRUCTIVE, f"{name} may change the system"
    return None, ""


def classify(script: str, *, home: str, roots: list[str] | tuple[str, ...], cwd: str | None = None) -> Verdict:
    v = Verdict()
    cwd = cwd or home
    text = re.sub(r"<#.*?#>", " ", script or "", flags=re.S)
    text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    if not text.strip():
        v.denied = "empty command"
        return v
    low = text.lower()
    for pat, why in DENY_PATTERNS:
        if re.search(pat, low, re.I | re.S):
            v.denied = why
            v.reasons.append(why)
            return v
    strings: list[str] = []

    def _keep(m: re.Match) -> str:
        strings.append(m.group(0))
        return f"\x00{len(strings) - 1}\x00"

    bare = _STR.sub(_keep, text)
    if DANGER_METHOD.search(bare):
        v.raise_to(Risk.DESTRUCTIVE, "calls a .NET method that deletes, kills or writes")
    for seg in _SPLIT.split(bare):
        seg = _ASSIGN.sub("", seg.strip())
        if not seg:
            continue
        for m in _REDIRECT.finditer(seg):   # 'x' > file.txt
            target = _PLACE.sub(lambda mm: strings[int(mm.group(1))], m.group(1))
            if target.lower() in ("$null", "&1", "&2") or target.startswith("&"):
                continue
            _check_write(v, [target], home, roots, cwd, "redirects output into a file")
        seg = _REDIRECT.sub(" ", seg).strip()
        if not seg:
            continue
        first = seg.split()[0]
        rest = seg[len(first):]
        if first.startswith("[") or first.startswith("\x00") and "::" in seg:
            m = re.search(r"::(\w+)", seg)
            if m and DANGER_STATIC.match(m.group(1)):
                v.raise_to(Risk.DESTRUCTIVE, f"calls [..]::{m.group(1)}")
            else:
                v.raise_to(Risk.READ, "expression")
            continue
        if first in (".", "&") or re.match(r"^\.[\\/]", first):
            v.raise_to(Risk.DESTRUCTIVE, "runs a script or program by path")
            continue
        if re.match(r"^(?:[$@\d\-=+*/!<>%,.]|\x00)", first) and first not in ("%",):
            v.raise_to(Risk.READ, "expression")
            continue
        name = first.lower()
        name = name[:-4] if name.endswith(".exe") and name != "where.exe" else name
        args = _PLACE.sub(lambda mm: strings[int(mm.group(1))], rest)
        r, why = _name_risk(name, args, args)
        if r is None:
            v.raise_to(Risk.DESTRUCTIVE, f"unknown command '{first}': asking first")
            continue
        if name in ADMIN_HINT:
            v.admin_hint = True
        toks = [t for t in _tokens(rest, strings) if not t.startswith("-")]
        if r >= Risk.WRITE_LOCAL and name not in ("start-process", "start", "saps", "clear-dnsclientcache", "ipconfig"):
            paths = [t for t in toks if PATHISH.search(t.strip("'\""))]
            if r == Risk.DESTRUCTIVE and name in DESTRUCTIVE_NAMES:
                for t in paths:
                    p = expand_path(t, home, cwd)
                    if p and protected(p, home):
                        v.denied = f"{name} on {p}: a drive, system or profile root"
                        v.reasons.append(v.denied)
                        return v
            if r == Risk.WRITE_LOCAL:
                _check_write(v, paths, home, roots, cwd, why)
                continue
        v.raise_to(r, why)
    return v


def _check_write(v: Verdict, tokens: list[str], home: str, roots, cwd: str, why: str) -> None:
    for t in tokens:
        p = expand_path(t, home, cwd)
        if p is None:
            continue
        v.paths.append(p)
        if not any(_inside(p, r) for r in roots):
            v.raise_to(Risk.DESTRUCTIVE, f"writes outside the allowed folders: {p}")
            return
    v.raise_to(Risk.WRITE_LOCAL, why)
