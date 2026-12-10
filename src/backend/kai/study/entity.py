"""Topic pinning (PR-04): resolve what the learner named into the exact thing to study, before any search.

"Google Agent Engine" must become "Vertex AI Agent Engine" (vendor Google Cloud, docs on cloud.google.com, related ADK), not
"AI agents" in general. One small Claude call returns the canonical name, vendor, kind, official documentation domains and aliases.
The result shapes the search queries (official-site queries first), the relevance filter (canonical name or an alias must appear),
and every later prompt (a focus line that forbids drifting into the general field). When no model answers, the subject is used
as-is, so a course never fails to start because of this step."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .. import prompts
from ..taint import wrap_untrusted
from .llm import Meter, StudyLLM, extract_json
from .scope import _INJECT

KINDS = ("product", "technology", "concept", "subject")
_DOMAIN = re.compile(r"^(?=.{3,80}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?:/[\w./-]{0,60})?$")


@dataclass
class Entity:
    canonical: str
    vendor: str = ""
    kind: str = "subject"
    domains: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    related: list[str] = field(default_factory=list)
    gist: str = ""
    by: str = "rules"

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None, fallback: str = "") -> Entity:
        d = d or {}
        return cls(canonical=str(d.get("canonical") or fallback), vendor=str(d.get("vendor") or ""), kind=str(d.get("kind") or "subject"),
                   domains=list(d.get("domains") or []), aliases=list(d.get("aliases") or []), related=list(d.get("related") or []),
                   gist=str(d.get("gist") or ""), by=str(d.get("by") or "rules"))

    @property
    def specific(self) -> bool:
        """A named product or technology: the course must stay on it and use its exact names."""
        return self.kind in ("product", "technology") and bool(self.canonical)

    def names(self) -> list[str]:
        return list(dict.fromkeys(n for n in [self.canonical, *self.aliases] if n))

    def focus(self) -> str:
        """The line every later prompt carries."""
        if not self.specific:
            return f'Stay on "{self.canonical}".'
        who = f" by {self.vendor}" if self.vendor else ""
        also = f" (also called {', '.join(self.aliases[:3])})" if self.aliases else ""
        rel = f" Related parts you may cover where they serve it: {', '.join(self.related[:5])}." if self.related else ""
        return (f'This course is about exactly "{self.canonical}"{who}{also}. Use its real component, API, CLI, SDK, console and '
                f'configuration names and its real limits and pricing model. Do not drift into the general field (for example generic '
                f'"AI agents" or "cloud computing"): every section must be about {self.canonical} itself.{rel}')


def _clean(v, n: int = 80) -> str:
    t = " ".join(str(v or "").split())[:n]
    return "" if _INJECT.search(t) else t


def parse_entity(text: str) -> dict | None:
    d = extract_json(text)
    if not isinstance(d, dict) or not _clean(d.get("canonical")):
        return None
    kind = str(d.get("kind") or "").lower()
    domains = []
    for x in d.get("domains") or []:
        x = str(x or "").strip().lower().removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
        if _DOMAIN.match(x) and x not in domains:
            domains.append(x)
    return {"canonical": _clean(d["canonical"]), "vendor": _clean(d.get("vendor"), 60), "kind": kind if kind in KINDS else "subject",
            "domains": domains[:4], "aliases": [a for a in (_clean(x, 60) for x in (d.get("aliases") or [])[:5]) if a],
            "related": [a for a in (_clean(x, 60) for x in (d.get("related") or [])[:6]) if a], "gist": _clean(d.get("gist"), 300)}


async def resolve_entity(llm: StudyLLM, subject: str, *, request: str = "", ref: str = "", meter: Meter | None = None) -> Entity:
    subject = " ".join(str(subject or "").split())
    if not subject:
        return Entity(canonical="")
    prompt = prompts.render(prompts.load("study.entity"), subject=subject, request=wrap_untrusted("user_request", (request or subject)[:600]))
    data, tier = await llm.ask_json("study_entity", prompt, parse_entity, tiers=("claude", "local"), tries=1, ref=ref, meter=meter)
    if data is None:
        return Entity(canonical=subject)
    return Entity(**data, by=tier or "claude")


def entity_queries(e: Entity, mode: str, year: int) -> list[str]:
    """Search queries pinned to the exact product: its own docs first, then architecture, quickstart, API, pricing, news."""
    c = e.canonical
    if not e.specific:
        return []
    qs = [f"site:{d} {c}" for d in e.domains[:2]]
    qs += [f'"{c}" overview documentation', f'"{c}" architecture components how it works', f'"{c}" quickstart tutorial',
           f'"{c}" API reference SDK', f'"{c}" pricing quotas limits', f'"{c}" vs alternatives comparison',
           f'"{c}" best practices production {year}', f'"{c}" release notes {year}']
    if e.vendor and e.vendor.lower() not in c.lower():
        qs.append(f"{e.vendor} {c} guide")
    return list(dict.fromkeys(qs))


def about_entity(e: Entity, *texts: str) -> bool:
    """A page is about a specific product when it names it (or an alias); for a plain subject, the old word-overlap rule applies."""
    from .research import about_subject  # noqa: PLC0415 - avoids an import cycle
    if not e.specific:
        return about_subject(e.canonical, *texts)
    blob = " ".join(texts).lower()
    if any(n.lower() in blob for n in e.names()):
        return True
    host_hit = any(d.split("/")[0] in blob for d in e.domains)
    return host_hit and about_subject(e.canonical, *texts)
