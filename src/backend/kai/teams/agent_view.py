"""The Agents builder and the Agents review page read from here: one structured picture of an agent (persona, skills with their tools, tools with
their risk, the agents it calls and how) from either a saved AGENT.md or a form that is not saved yet. No model call; files in, plain data out.

`options()` is what the builder can pick from. `describe()` is what the review shows. `compose()` turns the builder's form into a draft that goes
through the same lint, the same hash-bound verification file and the same approval as an agent Claude wrote: a person's click is the only way live."""
from __future__ import annotations

import datetime
from typing import Any

from ..onebrain.catalog import MCP, SKILL, TOOL, Catalog
from ..skillstudio import verify
from ..skillstudio.lint import LintReport
from ..skills import SkillError
from ..studio_common import has_secret
from ..tools_registry import Risk
from . import orchestrate
from .agent_studio import AgentDraft, AgentStudio, lint_agent
from .playbooks import role_from_text
from .spec import CREATION_PREFIXES, TIERS, RoleSpec, SpecError, risk_named

RISK_ORDER = [r.name for r in sorted(Risk)]
FORM_KEYS = ("name", "title", "description", "persona", "deliverable", "tools", "skills", "risk_ceiling", "tier", "pattern", "members", "rounds",
             "examples", "negative_phrases", "max_steps", "max_cost_usd")


def _cap(catalog: Catalog, name: str):
    c = catalog.get(name)
    return c if c is not None and c.kind in (TOOL, MCP) else None


def options(studio: AgentStudio) -> dict[str, Any]:
    """Everything the builder may pick: tools (that a team member may have), skills, other agents and the patterns."""
    cat, parent = studio.catalog_fn(), studio.parent_tools_fn()
    tools = [{"name": c.name, "kind": c.kind, "risk": c.risk, "description": " ".join(c.description.split())[:160], "healthy": c.healthy, "reason": c.reason}
             for c in sorted(cat.all(), key=lambda c: c.name)
             if c.kind in (TOOL, MCP) and c.name in parent and not c.name.startswith(CREATION_PREFIXES)]
    skills = []
    for c in sorted(cat.all(), key=lambda c: c.name):
        if c.kind != SKILL:
            continue
        risks = [(_cap(cat, t).risk if _cap(cat, t) else "READ") for t in c.tools]
        skills.append({"name": c.name.split(":", 1)[1], "description": " ".join(c.description.split())[:160], "tools": list(c.tools), "healthy": c.healthy,
                       "risk": max(risks, key=lambda x: risk_named(x), default="READ")})
    agents = [{"name": n, **{k: v[k] for k in ("title", "description", "status", "pattern", "members", "risk_ceiling")}} for n, v in sorted(studio._agents().items())]  # noqa: SLF001
    return {"tools": tools, "skills": skills, "agents": agents, "risks": RISK_ORDER, "tiers": list(TIERS),
            "patterns": [{"id": k, **v} for k, v in orchestrate.INFO.items()]}


def _tool_row(cat: Catalog, name: str, via: str, parent: frozenset[str]) -> dict[str, Any]:
    c = _cap(cat, name)
    mcp = name.startswith("mcp_")
    return {"name": name, "kind": "mcp" if mcp else "tool", "server": name.split("_", 2)[1] if mcp and name.count("_") >= 2 else "",
            "exists": c is not None, "risk": c.risk if c else "", "description": " ".join(c.description.split())[:200] if c else "",
            "healthy": bool(c and c.healthy), "reason": (c.reason if c else "not a tool Kai has") or "", "available": name in parent, "via": [via]}


def describe(studio: AgentStudio, d: AgentDraft, *, status: str = "unsaved", meta: dict | None = None, lint: LintReport | None = None) -> dict[str, Any]:
    """The structured view of a draft. `lint` is recomputed when not given."""
    cat, parent, agents = studio.catalog_fn(), studio.parent_tools_fn(), studio._agents()   # noqa: SLF001
    role = d.role
    rep = lint or filtered_lint(studio, d, editing=status != "unsaved")
    # skills, each with the tools it brings and its playbook text
    skills = []
    tool_rows: dict[str, dict] = {}
    for t in role.tools:
        tool_rows[t] = _tool_row(cat, t, "agent", parent)
    for s in role.skills:
        c = cat.get(f"skill:{s}")
        stools = list(c.tools) if c is not None else []
        skills.append({"name": s, "exists": c is not None, "healthy": bool(c and c.healthy), "description": " ".join(c.description.split())[:240] if c else "",
                       "body": (c.body if c else "")[:1500], "tools": stools})
        for t in stools:
            if t in tool_rows:
                tool_rows[t]["via"].append(f"skill:{s}")
            else:
                tool_rows[t] = _tool_row(cat, t, f"skill:{s}", parent)
    # the agents it calls, each with its own skills/tools so the page can show what a member brings
    members = []
    for m in role.members:
        a = agents.get(m)
        members.append({"id": m, "exists": a is not None, "title": (a or {}).get("title", m), "description": (a or {}).get("description", ""),
                        "status": (a or {}).get("status", "missing"), "pattern": (a or {}).get("pattern", "single"), "risk_ceiling": (a or {}).get("risk_ceiling", ""),
                        "tools": (a or {}).get("tools", []), "skills": (a or {}).get("skills", []), "has_members": bool((a or {}).get("members"))})
    worst = max([risk_named(role.risk_ceiling), *(risk_named(r["risk"], Risk.READ) for r in tool_rows.values() if r["risk"])], default=Risk.READ)
    for mem in members:
        if mem["risk_ceiling"]:
            worst = max(worst, risk_named(mem["risk_ceiling"]))
    layout = orchestrate.layout(role.pattern, role.role_id, role.members)
    files = [{"kind": "agent", "name": "AGENT.md", "path": f"agents/{role.role_id}/AGENT.md", "text": d.to_text()}] + [
        {"kind": "skill", "name": s["name"], "path": f"skills/{s['name']}/SKILL.md", "text": s["body"] or "", "exists": s["exists"]} for s in skills]
    servers: dict[str, list[str]] = {}
    for r in tool_rows.values():
        if r["kind"] == "mcp":
            servers.setdefault(r["server"] or "?", []).append(r["name"])
    mcp = [{"server": k, "tools": sorted(v)} for k, v in sorted(servers.items())]
    total_cost = round(0.5 * (role.max_cost_usd + sum(float(agents.get(m["id"], {}).get("max_cost_usd", 0.3)) for m in members)), 2)   # half the ceilings, as the planner estimates
    return {
        "name": role.role_id, "title": role.title, "description": role.description, "status": status, "version": (meta or {}).get("version"),
        "persona": role.persona_prompt, "deliverable": role.deliverable, "tier": role.tier, "risk_ceiling": role.risk_ceiling, "max_steps": role.max_steps,
        "max_cost_usd": role.max_cost_usd, "examples": d.examples, "negative_phrases": d.negative_phrases,
        "pattern": role.pattern, "rounds": role.rounds, "pattern_info": orchestrate.INFO[role.pattern], "layout": layout, "members": members,
        "skills": skills, "tools": sorted(tool_rows.values(), key=lambda r: (risk_named(r["risk"] or "READ", Risk.READ) * -1, r["name"])),
        "files": files, "mcp": mcp, "max_risk": Risk(worst).name, "estimated_cost_usd": total_cost, "agents_in_run": 1 + len(members) if role.pattern != "single" else 1,
        "findings": [{"level": f.level, "code": f.code, "message": f.message} for f in rep.findings], "ok": rep.ok, "text": d.to_text(),
    }


NEEDS_TESTS = AgentStudio.NEEDS_TESTS


def filtered_lint(studio: AgentStudio, d: AgentDraft, *, editing: bool) -> LintReport:
    """The agent lint without the checks that need Claude-written tests (the builder has none); every rule about what it may hold stays."""
    rep = lint_agent(d, studio.catalog_fn(), parent_tools=studio.parent_tools_fn(), parent_ceiling=studio.parent_ceiling, existing=studio._existing(),  # noqa: SLF001
                     editing=editing, agents=studio._agents())  # noqa: SLF001
    out = LintReport(max_risk=rep.max_risk)
    out.findings = [f for f in rep.findings if f.code not in NEEDS_TESTS]
    return out


def _split(v: Any) -> list[str]:
    if isinstance(v, str):
        v = v.replace("\n", ",").split(",")
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def draft_from_form(form: dict) -> AgentDraft:
    """A draft from the builder's fields. Raises SpecError on something that cannot be a role at all."""
    name = str(form.get("name") or "").strip().lower()
    if not name:
        raise SpecError("give the agent a name")
    tier = str(form.get("tier") or "H1")
    role = RoleSpec.from_dict({
        "role_id": name, "title": str(form.get("title") or name).strip(), "description": str(form.get("description") or "").strip(),
        "persona_prompt": str(form.get("persona") or "").strip(), "deliverable": str(form.get("deliverable") or "").strip(),
        "tools": _split(form.get("tools")), "skills": _split(form.get("skills")), "risk_ceiling": str(form.get("risk_ceiling") or "READ").upper(),
        "tier": tier if tier in TIERS else "H1", "pattern": str(form.get("pattern") or "single").lower(), "members": _split(form.get("members")),
        "rounds": int(form.get("rounds") or 1), "max_steps": int(form.get("max_steps") or 10), "max_cost_usd": float(form.get("max_cost_usd") or 0.3),
        "origin": "library"})
    if role.pattern != str(form.get("pattern") or "single").lower():
        raise SpecError(f"unknown pattern {form.get('pattern')!r}")
    return AgentDraft(role, _split(form.get("examples")), _split(form.get("negative_phrases")))


def preview(studio: AgentStudio, form: dict) -> dict[str, Any]:
    """Lint and describe a form without saving anything: the builder calls this as you type."""
    try:
        d = draft_from_form(form)
    except (SpecError, ValueError) as e:
        return {"ok": False, "error": str(e), "findings": [{"level": "error", "code": "FORM", "message": str(e)}]}
    exists = d.name in studio._existing()   # noqa: SLF001
    return describe(studio, d, status="existing" if exists else "unsaved")


def compose(studio: AgentStudio, form: dict) -> dict[str, Any]:
    """Save the builder's agent as a draft (new) or a staged change (existing). It is written by a person, so there is no model review or trial;
    the verification file says so. Lint errors block it. Going live is still `studio.approve`, which only a person's click calls."""
    d = draft_from_form(form)
    rep = filtered_lint(studio, d, editing=d.name in studio._existing())   # noqa: SLF001
    text = d.to_text()
    if has_secret(text):
        rep.add("error", "SECRET", "the text contains something that looks like a key, token or password")
    if not rep.ok:
        return {"kind": "invalid", "name": d.name, "findings": [{"level": f.level, "code": f.code, "message": f.message} for f in rep.findings]}
    lib, existing = studio.lib, studio._existing()   # noqa: SLF001
    report = {"hash": verify.text_hash(text), "created_at": datetime.datetime.now(datetime.UTC).isoformat(), "rounds": 0, "manual": True, "passed": True,
              "lint": {"ok": True, "max_risk": rep.max_risk, "findings": [{"level": f.level, "code": f.code, "message": f.message} for f in rep.findings]},
              "review": {"ok": True, "manual": True, "verdict": "written by you; no model review"},
              "routing": {"ok": True, "manual": True, "positives": "-", "negatives": "-", "regressions": 0, "probes": 0, "failures": []},
              "trial": {"ok": True, "manual": True, "status": "not run: use Try before you approve", "final": "", "steps": 0, "checks": [], "python": "", "error": ""}}
    try:
        if d.name not in existing:
            lib.add_skill(d.name, text, source=verify.STUDIO_SOURCE, created_by="builder", status="draft")
            verify.save_report(lib, d.name, report)
            studio._queue_approval(studio.KIND, d.name)   # noqa: SLF001
            kind = "drafted"
        elif lib._meta(d.name).get("status") == "draft":   # noqa: SLF001 - a draft is rewritten in place
            lib.edit_skill(d.name, text, modified_by="builder")
            verify.save_report(lib, d.name, report)
            studio._queue_approval(studio.KIND, d.name)   # noqa: SLF001
            kind = "drafted"
        else:
            lib.stage(d.name, text)
            verify.save_report(lib, d.name, report, pending=True)
            studio._queue_approval(f"{studio.KIND}_edit", d.name)   # noqa: SLF001
            kind = "staged"
    except SkillError as e:
        return {"kind": "invalid", "name": d.name, "findings": [{"level": "error", "code": "SAVE", "message": str(e)}]}
    studio._record("compose", d.name, kind=kind)   # noqa: SLF001
    return {"kind": kind, "name": d.name, "findings": [{"level": f.level, "code": f.code, "message": f.message} for f in rep.findings]}


def inspect(studio: AgentStudio, name: str) -> dict[str, Any]:
    """The review page's payload: the live agent, and the staged change beside it when there is one."""
    lib = studio.lib
    meta = lib._meta(name)   # noqa: SLF001
    live_text = lib.read_skill(name)
    pending = lib.pending_text(name)
    text = pending or live_text
    d = _draft(text, name)
    out = describe(studio, d, status=meta.get("status", ""), meta=meta)
    rep = verify.load_report(lib, name, pending=pending is not None)
    out.update({"staged": pending is not None, "uses": meta.get("uses", 0), "success_rate": meta.get("success_rate"), "source": meta.get("source", ""),
                "verified": verify.check(lib, name, pending=pending is not None)[0] if meta.get("source") == verify.STUDIO_SOURCE else None,
                "report": _report_view(rep)})
    if pending is not None:
        live = describe(studio, _draft(live_text, name), status=meta.get("status", ""), meta=meta)
        out["changes"] = diff_views(live, out)
        out["live"] = {"tools": [t["name"] for t in live["tools"]], "skills": [s["name"] for s in live["skills"]], "members": [m["id"] for m in live["members"]],
                       "pattern": live["pattern"]}
    return out


def _draft(text: str, name: str) -> AgentDraft:
    from .agent_studio import draft_from_text  # noqa: PLC0415
    return draft_from_text(text, name)


def _report_view(rep: dict | None) -> dict | None:
    if not rep:
        return None
    return {"passed": rep.get("passed"), "manual": bool(rep.get("manual")), "created_at": rep.get("created_at"),
            "checks": [{"name": k, "ok": bool((rep.get(k) or {}).get("ok")), "detail": _detail(k, rep.get(k) or {})} for k in ("lint", "review", "routing", "trial")]}


def _detail(kind: str, c: dict) -> str:
    if c.get("manual"):
        return str(c.get("verdict") or c.get("status") or "skipped: written by you")
    if kind == "lint":
        return f"{len(c.get('findings') or [])} finding(s), highest risk {c.get('max_risk', '?')}"
    if kind == "review":
        return str(c.get("verdict") or ("skipped" if c.get("skipped") else ""))
    if kind == "routing":
        return f"picked for {c.get('positives', '?')} right requests, not for {c.get('negatives', '?')} wrong ones"
    return str(c.get("status") or "") + (f": {c['final'][:160]}" if c.get("final") else "")


def diff_views(old: dict, new: dict) -> dict[str, list[str]]:
    """What a staged change adds and removes among tools, skills and agents called, plus a changed pattern."""
    out: dict[str, list[str]] = {}
    for key, pick in (("tools", lambda v: [t["name"] for t in v["tools"]]), ("skills", lambda v: [s["name"] for s in v["skills"]]),
                      ("members", lambda v: [m["id"] for m in v["members"]])):
        a, b = set(pick(old)), set(pick(new))
        out[f"{key}_added"], out[f"{key}_removed"] = sorted(b - a), sorted(a - b)
    out["pattern"] = [old["pattern"], new["pattern"]] if old["pattern"] != new["pattern"] else []
    return out


# ---------------------------------------------------------------------------------------------- describe -> form, and try before saving
def form_of(d: AgentDraft) -> dict[str, Any]:
    r = d.role
    return {"name": r.role_id, "title": r.title, "description": r.description, "persona": r.persona_prompt, "deliverable": r.deliverable, "tools": list(r.tools),
            "skills": list(r.skills), "risk_ceiling": r.risk_ceiling, "tier": r.tier, "pattern": r.pattern, "members": list(r.members), "rounds": r.rounds,
            "examples": list(d.examples), "negative_phrases": list(d.negative_phrases)}


async def suggest(studio: AgentStudio, request: str, form: dict | None = None) -> dict[str, Any]:
    """The Describe tab: one Claude call turns a sentence (or a change to the form so far) into a filled form. Nothing is saved or run; the
    form it returns is what the Configure tab shows, so the two stay in sync."""
    from .agent_studio import author_agent  # noqa: PLC0415

    current, name = "", ""
    if form and str(form.get("name") or "").strip():
        try:
            cur = draft_from_form(form)
            current, name = cur.to_text(), cur.name
        except (SpecError, ValueError):
            current = ""
    d = await author_agent(studio.ask, request.strip(), studio.catalog_fn(), studio.parent_tools_fn(), existing=list(studio._existing()),   # noqa: SLF001
                           current=current, change=request.strip() if current else "", name=name)
    return {"form": form_of(d), "view": describe(studio, d, status="existing" if d.name in studio._existing() else "unsaved")}   # noqa: SLF001


async def try_form(studio: AgentStudio, form: dict, sample: str) -> dict[str, Any]:
    """The Test pane: a dry run of the agent as it is in the form (nothing is sent or changed). It runs this agent alone; the agents it calls are not run."""
    from ..skillstudio.trial import run_trial  # noqa: PLC0415

    d = draft_from_form(form)
    rep = filtered_lint(studio, d, editing=d.name in studio._existing())   # noqa: SLF001
    if not rep.ok:
        return {"passed": False, "status": "blocked", "final": "", "steps": [], "notes": "Fix the problems under Checks first: " + "; ".join(f.message for f in rep.errors[:3])}
    t = await run_trial(d, studio._runner_for(d), studio.ask, max_risk=rep.max_risk, sample=sample.strip() or d.role.deliverable)   # noqa: SLF001
    return {"passed": t.ok, "status": t.status, "final": t.final[:3000], "notes": t.notes(),
            "steps": [{"tool": s.get("tool", ""), "status": s.get("status", ""), "dry": bool(s.get("dry"))} for s in t.steps][:30]}
