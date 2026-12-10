"""Human approval gate: draft skills (scan + sandbox + activate) and risky actions."""
import datetime
import re

from .skills import SkillLibrary
from .skillstudio import verify
from .store import Store, dbcall

INJECTION = re.compile(
    r"(ignore (all |any )?(previous|prior|above) instructions|disregard .{0,20}instructions|"
    r"curl [^\n|]*\|\s*(sh|bash)|exfiltrate|send .{0,30}(\.env|api key|password)|[​-‏⁠﻿])",
    re.I)


def scan_injection(text: str) -> bool:
    return bool(INJECTION.search(text))


class Approvals:
    def __init__(self, store: Store, skills: SkillLibrary, sandbox=lambda name: True, libs: dict[str, SkillLibrary] | None = None):
        """`libs` maps an extra approval kind to its library (Agent Studio: `agent` / `agent_edit` -> the agent library, PTM-70); skills stay as they were."""
        self.st, self.skills, self.sandbox = store, skills, sandbox
        self.libs = libs or {}

    @dbcall
    def pending(self):
        return [dict(r) for r in self.st.conn.execute(
            "select * from approval where status='pending' order by id")]

    @dbcall
    def decide(self, aid, approve: bool):
        row = self.st.conn.execute("select * from approval where id=?", (aid,)).fetchone()
        if row is None or row["status"] != "pending":
            raise ValueError(f"approval {aid} not pending")
        if row["kind"] == "skill":
            self._skill(row["ref"], approve)
        elif row["kind"] == "skill_edit":
            self._skill_edit(row["ref"], approve)
        elif row["kind"] in self.libs:   # an agent made or changed in chat: same gate, its own library and file
            self._item(self.libs[row["kind"]], row["ref"], approve, edit=row["kind"].endswith("_edit"))
        else:
            self._action(row["ref"], approve)
        with self.st.conn:
            self.st.conn.execute("update approval set status=?, decided_at=? where id=?",
                                 ("approved" if approve else "rejected",
                                  datetime.datetime.now(datetime.UTC).isoformat(), aid))

    def _skill(self, name, approve):
        if not approve:
            self.skills.set_status(name, "archived")
            return
        text = (self.skills.skills_dir / name / "SKILL.md").read_text(encoding="utf-8")
        if scan_injection(text):
            raise ValueError(f"injection pattern found in skill {name}")
        if self.skills._meta(name).get("source") == verify.STUDIO_SOURCE:   # PSK-17: a chat-made skill goes live only as the text that passed every check
            ok, why = verify.check(self.skills, name)
            if not ok:
                raise ValueError(f"skill {name}: {why}")
        if not self.sandbox(name):
            raise ValueError(f"sandbox test failed for skill {name}")
        self.skills.set_status(name, "active")

    def _skill_edit(self, name, approve):
        """PSK-17: a staged edit replaces the live text only when it is exactly what passed every check; rejecting discards it."""
        if not approve:
            self.skills.discard_pending(name)
            return
        text = self.skills.pending_text(name)
        if text is None:
            raise ValueError(f"skill {name}: there is no staged change to activate")
        if scan_injection(text):
            raise ValueError(f"injection pattern found in the staged change to skill {name}")
        ok, why = verify.check(self.skills, name, pending=True)
        if not ok:
            raise ValueError(f"skill {name}: {why}")
        self.skills.promote_pending(name, modified_by="chat")

    def _item(self, lib: SkillLibrary, name: str, approve: bool, *, edit: bool) -> None:
        """PTM-70: `_skill` / `_skill_edit` for another library: a studio-made item goes live only as the exact text that passed every check."""
        if not approve:
            if edit:
                lib.discard_pending(name)
            else:
                lib.set_status(name, "archived")
            return
        text = lib.pending_text(name) if edit else (lib._dir(name) / lib.FILE).read_text(encoding="utf-8")   # noqa: SLF001
        if text is None:
            raise ValueError(f"{lib.NOUN} {name}: there is no staged change to activate")
        if scan_injection(text):
            raise ValueError(f"injection pattern found in {lib.NOUN} {name}")
        if edit or lib._meta(name).get("source") == verify.STUDIO_SOURCE:   # noqa: SLF001
            ok, why = verify.check(lib, name, pending=edit)
            if not ok:
                raise ValueError(f"{lib.NOUN} {name}: {why}")
        if edit:
            lib.promote_pending(name, modified_by="chat")
        else:
            lib.set_status(name, "active")

    def _action(self, ref, approve):
        tid = int(ref.split(":")[1])
        self.st.transition(tid, "Running" if approve else "Failed")
