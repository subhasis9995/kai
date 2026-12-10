"""Skill library: SKILL.md + meta.json folders, semantic lookup (active only), lessons join."""
import datetime
import difflib
import hashlib
import json
import logging
import math
import re
import shutil
from pathlib import Path

from .paths import skills_dir, state_dir

log = logging.getLogger(__name__)


class SkillError(Exception):
    pass


# draft: written, not yet approved · active: callable · disabled: switched off by the user (reversible) · archived: retired
STATUSES = ("draft", "active", "disabled", "archived")


DIM = 256


def hash_embed(text: str) -> list[float]:
    """Deterministic bag-of-words hashing embedding. Offline fallback / test embedder."""
    v = [0.0] * DIM
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
    return v


def _cos(a, b):
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb) if na and nb else 0.0


def _parse_phrases(val) -> list[str]:
    if not val:
        return []
    if isinstance(val, (list, tuple)):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        val = val.strip()
        if val.startswith("[") and val.endswith("]"):
            try:
                parsed = json.loads(val)
                if isinstance(parsed, list):
                    return [str(x).strip() for x in parsed if str(x).strip()]
            except (json.JSONDecodeError, ValueError):
                pass
        return [x.strip() for x in val.split(",") if x.strip()]
    return []


def _matches_negative(query: str, phrases: list[str]) -> bool:
    q_norm = (query or "").lower()
    for p in phrases:
        clean = p.strip().lower()
        if not clean:
            continue
        pat = r"\b" + re.escape(clean) + r"\b"
        if re.search(pat, q_norm, re.IGNORECASE):
            return True
    return False


def _front(text):
    m = re.match(r"---\n(.*?)\n---\n?(.*)", text, re.S)
    if not m:
        return {}, text
    meta = {}
    lines = m.group(1).splitlines()
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ":" in ln:
            k, v = ln.split(":", 1)
            k, v = k.strip(), v.strip()
            if not v and i + 1 < len(lines) and lines[i + 1].strip().startswith("-"):
                items = []
                while i + 1 < len(lines) and lines[i + 1].strip().startswith("-"):
                    i += 1
                    items.append(lines[i].strip().lstrip("-").strip())
                meta[k] = items
            else:
                meta[k] = v
        i += 1
    if "negative_phrases" in meta:
        meta["negative_phrases"] = _parse_phrases(meta["negative_phrases"])
    return meta, m.group(2)


class SkillLibrary:
    """PTM-10: the folder library behind skills. `FILE`, `NOUN` and `_items_dir` are the only things that name a kind of item, so
    `teams.agents.AgentLibrary` (AGENT.md folders) reuses stage / promote / trash / history / status / `record_use` unchanged."""
    FILE = "SKILL.md"
    NOUN = "skill"

    @staticmethod
    def _items_dir(root) -> Path:
        return skills_dir(root)

    def __init__(self, root, embed=hash_embed):
        self.root = Path(root)
        self.skills_dir = self._items_dir(self.root)
        self.lessons_dir = state_dir(self.root) / "lessons"
        self.embed = embed
        self._meta_cache: dict[str, tuple[float, dict]] = {}   # name -> (meta.json mtime, parsed meta)
        self._front_cache: dict[Path, tuple[float, dict]] = {}  # SKILL.md path -> (mtime, front matter)
        self._listeners: list = []   # PSK-02: called after every change that can alter what the brain may pick

    def subscribe(self, cb) -> None:
        """Register a no-argument callback fired after add / edit / status change / delete (the brain refreshes its catalog)."""
        self._listeners.append(cb)

    def _notify(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except (RuntimeError, ValueError, TypeError, OSError, AttributeError):  # a listener must never undo or fail the change itself
                log.warning("skill change listener failed", exc_info=True)

    def _dir(self, name):
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
            raise SkillError(f"invalid {self.NOUN} name: {name}")
        d = self.skills_dir / name
        if not (d / self.FILE).exists():
            raise SkillError(f"unknown {self.NOUN}: {name}")
        return d

    def _meta(self, name):
        """Cached by meta.json's mtime: `list_skills`/`all_skills` call this once per skill per lookup, and a skill's
        metadata only changes through `_write_meta` (or an edit on disk), so re-parsing it every call is pure waste."""
        p = self._dir(name) / "meta.json"
        mtime = p.stat().st_mtime
        cached = self._meta_cache.get(name)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        meta = json.loads(p.read_text(encoding="utf-8"))
        self._meta_cache[name] = (mtime, meta)
        return meta

    def _write_meta(self, name, meta):
        (self._dir(name) / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        self._meta_cache.pop(name, None)  # next _meta() re-reads (and re-caches) rather than serving the old mtime's value

    def _front_matter(self, p: Path) -> dict:
        mtime = p.stat().st_mtime
        cached = self._front_cache.get(p)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        fm, _ = _front(p.read_text(encoding="utf-8"))
        self._front_cache[p] = (mtime, fm)
        return fm

    def all_skills(self):
        out = []
        for d in sorted(self.skills_dir.glob(f"*/{self.FILE}")) if self.skills_dir.exists() else []:
            name = d.parent.name
            fm = self._front_matter(d)
            out.append({"name": name, "description": fm.get("description", ""), "negative_phrases": fm.get("negative_phrases", []),
                        "max_risk": self._max_risk(name), **self._meta(name)})
        return out

    def _max_risk(self, name) -> str:
        """PSK-30: the highest risk of the tools a Skill Studio skill uses, from its verification report ('' for a skill without one)."""
        try:
            rep = json.loads((self.skills_dir / name / "verification.json").read_text(encoding="utf-8"))
            return str(rep.get("lint", {}).get("max_risk", ""))
        except (OSError, ValueError, AttributeError):
            return ""

    def list_skills(self, query, k=3):
        q = self.embed(query)
        scored = []
        for s in self.all_skills():
            if s["status"] != "active":
                continue
            if _matches_negative(query, s.get("negative_phrases", [])):
                continue
            sc = _cos(q, self.embed(s["description"]))
            scored.append((sc, s))
        scored.sort(key=lambda t: -t[0])
        return [{"name": s["name"], "description": s["description"], "score": round(sc, 3)}
                for sc, s in scored[:k] if sc > 0]

    def load_skill(self, name):
        d = self._dir(name)
        if self._meta(name)["status"] != "active":
            raise SkillError(f"skill not active: {name}")
        text = (d / self.FILE).read_text(encoding="utf-8")
        pitfalls = []
        if self.lessons_dir.exists():
            for f in sorted(self.lessons_dir.glob("*.md")):
                fm, body = _front(f.read_text(encoding="utf-8"))
                if fm.get("skill") == name:
                    pitfalls.append(f"- {body.strip()}")
        if pitfalls:
            text += "\n\n## Known pitfalls\n" + "\n".join(pitfalls) + "\n"
        return text

    def record_use(self, name, success: bool):
        m = self._meta(name)
        total = m["success_rate"] * m["uses"] + (1 if success else 0)
        m["uses"] += 1
        m["success_rate"] = round(total / m["uses"], 4)
        m["last_used"] = datetime.datetime.now(datetime.UTC).isoformat()
        self._write_meta(name, m)

    def retire_candidates(self, now=None, min_uses=10, min_rate=0.6, idle_days=90):
        now = now or datetime.datetime.now(datetime.UTC)
        out = []
        for s in self.all_skills():
            if s["status"] != "active":
                continue
            last = s.get("last_used")
            idle = last and (now - datetime.datetime.fromisoformat(last)).days >= idle_days
            if (s["uses"] >= min_uses and s["success_rate"] < min_rate) or idle:
                out.append(s["name"])
        return out

    def retire(self, name):
        self.set_status(name, "archived")

    def set_status(self, name, status):
        if status not in STATUSES:
            raise SkillError(f"invalid status: {status}")
        m = self._meta(name)
        if status == "active" and m.get("status") == "draft" and m.get("source") == "studio":
            from .skillstudio import verify  # noqa: PLC0415 - verify imports this module
            ok, why = verify.check(self, name)   # PSK-17: no road to "active" (REST, chat, approval) skips the verification
            if not ok:
                raise SkillError(why)
        m["status"] = status
        self._write_meta(name, m)
        self._notify()

    def propose_update(self, name, new_text):
        """Archive current text as history/v<N>.md, write new text, bump version, back to draft."""
        d = self._dir(name)
        m = self._meta(name)
        hist = d / "history"
        hist.mkdir(exist_ok=True)
        (hist / f"v{m['version']}.md").write_text((d / self.FILE).read_text(encoding="utf-8"), encoding="utf-8")
        (d / self.FILE).write_text(new_text, encoding="utf-8")
        m["version"] += 1
        m["status"] = "draft"
        self._write_meta(name, m)
        self._notify()

    def diff_pending(self, name):
        d = self._dir(name)
        prev = d / "history" / f"v{self._meta(name)['version'] - 1}.md"
        old = prev.read_text(encoding="utf-8").splitlines() if prev.exists() else []
        new = (d / self.FILE).read_text(encoding="utf-8").splitlines()
        return "\n".join(difflib.unified_diff(old, new, "previous", "proposed", lineterm=""))

    def content_hash(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def read_skill(self, name):
        """Raw SKILL.md text (any status) — for review/editing."""
        return (self._dir(name) / self.FILE).read_text(encoding="utf-8")

    def edit_skill(self, name, text, modified_by="user"):
        """Human edit: archive old text to history, bump version, keep status."""
        d = self._dir(name)
        m = self._meta(name)
        hist = d / "history"
        hist.mkdir(exist_ok=True)
        old_text = (d / self.FILE).read_text(encoding="utf-8")
        (hist / f"v{m['version']}.md").write_text(old_text, encoding="utf-8")
        (d / self.FILE).write_text(text, encoding="utf-8")
        m["version"] += 1
        m["hash"] = self.content_hash(text)
        prov = m.get("provenance", {})
        prov["last_modified_by"] = modified_by
        prov["last_modified_at"] = datetime.datetime.now(datetime.UTC).isoformat()
        m["provenance"] = prov
        self._write_meta(name, m)
        self._notify()
        return m["version"]

    def add_skill(self, name, text, source="chat", created_by="user", source_task_id=None, kind="markdown", status="active"):
        """Human or agent-authored skill with signed hash and provenance."""
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
            raise SkillError(f"invalid {self.NOUN} name: {name}")
        if status not in STATUSES:
            raise SkillError(f"invalid status: {status}")
        d = self.skills_dir / name
        if d.exists():
            raise SkillError(f"skill already exists: {name}")
        d.mkdir(parents=True)
        (d / self.FILE).write_text(text, encoding="utf-8")
        h = self.content_hash(text)
        now_str = datetime.datetime.now(datetime.UTC).isoformat()
        meta = {
            "version": 1,
            "status": status,
            "uses": 0,
            "success_rate": 1.0,
            "source": source,
            "kind": kind,
            "hash": h,
            "provenance": {
                "created_by": created_by,
                "source_task_id": source_task_id,
                "created_at": now_str,
            },
        }
        self._write_meta(name, meta)
        self._notify()

    # ---- PSK-03: staged edits (the live version keeps serving until the user approves) ----
    def stage(self, name: str, text: str) -> None:
        d = self._dir(name)
        (d / "pending").mkdir(exist_ok=True)
        (d / "pending" / self.FILE).write_text(text, encoding="utf-8")

    def pending_text(self, name: str) -> str | None:
        p = self._dir(name) / "pending" / self.FILE
        return p.read_text(encoding="utf-8") if p.exists() else None

    def discard_pending(self, name: str) -> None:
        shutil.rmtree(self._dir(name) / "pending", ignore_errors=True)

    def promote_pending(self, name: str, modified_by="user") -> int:
        text = self.pending_text(name)
        if text is None:
            raise SkillError(f"no pending change for skill: {name}")
        v = self.edit_skill(name, text, modified_by=modified_by)
        self.discard_pending(name)
        return v

    # ---- PSK-03: delete is a move to .trash (restorable), never a hard remove ----
    @property
    def trash_dir(self) -> Path:
        return self.skills_dir / ".trash"

    def _check_name(self, name):
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
            raise SkillError(f"invalid {self.NOUN} name: {name}")

    def delete_skill(self, name: str) -> str:
        d = self._dir(name)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%S%f")
        dest = self.trash_dir / f"{name}-{stamp}"
        shutil.move(str(d), str(dest))
        self._meta_cache.pop(name, None)
        self._notify()
        return dest.name

    def list_trash(self) -> list[dict]:
        out = []
        for p in sorted(self.trash_dir.iterdir()) if self.trash_dir.exists() else []:
            m = re.fullmatch(r"(.+)-(\d{8}T\d{12})", p.name)
            if p.is_dir() and m:
                out.append({"name": m.group(1), "stamp": m.group(2), "path": p.name})
        return out

    def restore_skill(self, name: str) -> None:
        self._check_name(name)
        items = [t for t in self.list_trash() if t["name"] == name]
        if not items:
            raise SkillError(f"not in trash: {name}")
        if (self.skills_dir / name).exists():
            raise SkillError(f"skill already exists: {name}")
        shutil.move(str(self.trash_dir / items[-1]["path"]), str(self.skills_dir / name))
        self._meta_cache.pop(name, None)
        self._notify()

    def purge_trash(self, days: int = 30, now=None) -> int:
        # age comes from the stamp in the folder name (a rename keeps the folder's old mtime, so mtime would purge a just-deleted skill)
        cutoff = (now or datetime.datetime.now(datetime.UTC)) - datetime.timedelta(days=days)
        n = 0
        for t in self.list_trash():
            p = self.trash_dir / t["path"]
            when = datetime.datetime.strptime(t["stamp"], "%Y%m%dT%H%M%S%f").replace(tzinfo=datetime.UTC)
            if when < cutoff:
                shutil.rmtree(p, ignore_errors=True)
                n += 1
        return n

    def list_versions(self, name: str) -> list[dict]:
        """List all historical and current versions of a skill."""
        d = self._dir(name)
        m = self._meta(name)
        current_v = m["version"]
        versions = []

        hist = d / "history"
        if hist.exists():
            for f in sorted(hist.glob("v*.md")):
                v_num_match = re.search(r"v(\d+)\.md$", f.name)
                if v_num_match:
                    v_num = int(v_num_match.group(1))
                    text = f.read_text(encoding="utf-8")
                    versions.append({
                        "version": v_num,
                        "hash": self.content_hash(text),
                        "is_current": False,
                    })

        # Add current version
        cur_text = (d / self.FILE).read_text(encoding="utf-8")
        versions.append({
            "version": current_v,
            "hash": m.get("hash") or self.content_hash(cur_text),
            "is_current": True,
        })
        versions.sort(key=lambda x: x["version"], reverse=True)
        return versions

    def diff_versions(self, name: str, v1: int | None = None, v2: int | None = None) -> str:
        """Unified diff between two versions (defaults to current vs previous)."""
        d = self._dir(name)
        m = self._meta(name)
        cur_v = m["version"]

        if v2 is None:
            v2 = cur_v
        if v1 is None:
            v1 = max(1, v2 - 1)

        def get_v_text(v: int) -> str:
            if v == cur_v:
                return (d / self.FILE).read_text(encoding="utf-8")
            old_file = d / "history" / f"v{v}.md"
            if old_file.exists():
                return old_file.read_text(encoding="utf-8")
            raise SkillError(f"Version {v} not found for skill {name}")

        text1 = get_v_text(v1).splitlines()
        text2 = get_v_text(v2).splitlines()
        return "\n".join(difflib.unified_diff(text1, text2, f"v{v1}", f"v{v2}", lineterm=""))

    def rollback(self, name: str, target_version: int) -> int:
        """Roll back skill to an earlier version, archiving current into history."""
        d = self._dir(name)
        m = self._meta(name)
        cur_v = m["version"]
        if target_version == cur_v:
            return cur_v

        target_file = d / "history" / f"v{target_version}.md"
        if not target_file.exists():
            raise SkillError(f"Cannot rollback: version {target_version} does not exist in history")

        target_text = target_file.read_text(encoding="utf-8")
        # Edit skill creates history entry for current version, then writes target_text
        return self.edit_skill(name, target_text, modified_by=f"rollback_to_v{target_version}")

    def enable_skill(self, name: str) -> None:
        self.set_status(name, "active")

    def disable_skill(self, name: str) -> None:
        self.set_status(name, "disabled")

    def test_run(self, name: str, computer=None, browser=None) -> dict:
        """Run verification/test on a skill. Generated code skills run strictly in sandbox."""
        d = self._dir(name)
        m = self._meta(name)
        text = (d / self.FILE).read_text(encoding="utf-8")
        kind = m.get("kind", "markdown")

        # 1. Code skills: must run strictly in sandbox
        if kind == "code_sandbox" or "```python" in text:
            code_match = re.search(r"```python\s*(.*?)\s*```", text, re.DOTALL)
            if code_match:
                code_snippet = code_match.group(1).strip()
                if computer is not None:
                    # Run inside AppContainer sandbox
                    res = computer.run(["python", "-c", code_snippet])
                    return {
                        "ok": res.returncode == 0,
                        "output": res.stdout or res.stderr,
                        "exit_code": res.returncode,
                        "sandbox": True,
                    }
                # PSK-01: without a sandbox nothing was run, so this is NOT a pass (a code skill stays non-activatable)
                return {
                    "ok": False,
                    "reason": "unverified",
                    "error": "sandbox offline: the code was not run",
                    "sandbox": False,
                }

        # 2. Markdown / instruction skills: validate frontmatter & syntax
        fm, body = _front(text)
        if not body.strip():
            return {"ok": False, "error": "Skill body is empty"}

        return {
            "ok": True,
            "output": f"Skill '{name}' (v{m['version']}) parsed successfully with {len(body)} characters.",
            "frontmatter": fm,
        }
