"""PSK-12: Claude drafts (or revises) one skill as strict JSON. Every call is the gateway's Claude-only `skill_author` kind (PSK-10).

The draft is only a proposal: nothing is written to disk here, and nothing in it is trusted until lint, review, routing, the dry-run
trial and the user's approval (PSK-13..17) have passed."""
import re
from dataclasses import dataclass, field

from .. import prompts
from ..jsonx import first_json_object
from ..onebrain.catalog import MCP, TOOL, Catalog


class DraftError(Exception):
    """Claude's reply could not be turned into a draft, even after one repair attempt."""


@dataclass
class Draft:
    name: str
    description: str
    when_to_use: str
    examples: list[str]
    triggers: list[str]
    negative_phrases: list[str]
    tools: list[str]
    body: str
    positive: list[str] = field(default_factory=list)
    negative: list[str] = field(default_factory=list)
    sample_input: str = ""
    acceptance: list[str] = field(default_factory=list)
    python: str | None = None
    team: str = ""      # PTM-54: run this skill as a team of agents with this playbook (a name under src/ai/teams)

    @property
    def kind(self) -> str:
        return "code_sandbox" if self.python else "markdown"

    def to_skill_md(self) -> str:
        """SKILL.md in the format both frontmatter parsers read: one `key: value` per line, lists joined the way the catalog splits them."""
        def one(v) -> str:
            return " ".join(str(v).split())
        fm = [("name", self.name), ("description", one(self.description)), ("when_to_use", one(self.when_to_use)),
              ("examples", " | ".join(one(x) for x in self.examples)),
              ("triggers", " | ".join(one(x) for x in self.triggers)),
              ("negative_phrases", ", ".join(one(x).replace(",", " ") for x in self.negative_phrases)),
              ("tools", ", ".join(one(x) for x in self.tools)), ("team", one(self.team))]
        head = "\n".join(f"{k}: {v}" for k, v in fm if v)
        text = f"---\n{head}\n---\n{self.body.strip()}\n"
        if self.python:
            text += f"\n## Code\n```python\n{self.python.strip()}\n```\n"
        return text


def _strs(d: dict, key: str, required: bool = True) -> list[str]:
    v = d.get(key)
    if v is None and not required:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise DraftError(f"`{key}` must be a list of strings")
    return [x.strip() for x in v if x.strip()]


def _text(d: dict, key: str, required: bool = True) -> str:
    v = d.get(key)
    if v is None and not required:
        return ""
    if not isinstance(v, str) or (required and not v.strip()):
        raise DraftError(f"`{key}` must be a non-empty string")
    return v.strip()


def normalise_name(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")


def parse_draft(text: str) -> Draft:
    d = first_json_object(text or "", lambda x: "body" in x or "name" in x)
    if d is None:
        raise DraftError("the reply was not a JSON object")
    tests = d.get("tests")
    if not isinstance(tests, dict):
        raise DraftError("`tests` must be an object with positive, negative and sample_input")
    py = d.get("python")
    if py is not None and not isinstance(py, str):
        raise DraftError("`python` must be a string or null")
    return Draft(
        name=normalise_name(_text(d, "name")), description=_text(d, "description"), when_to_use=_text(d, "when_to_use", required=False),
        examples=_strs(d, "examples"), triggers=_strs(d, "triggers", required=False),
        negative_phrases=_strs(d, "negative_phrases", required=False), tools=_strs(d, "tools", required=False), body=_text(d, "body"),
        positive=_strs(tests, "positive"), negative=_strs(tests, "negative"), sample_input=_text(tests, "sample_input", required=False),
        acceptance=_strs(d, "acceptance", required=False), python=(py.strip() or None) if isinstance(py, str) else None,
        team=normalise_name(_text(d, "team", required=False)))


def tool_lines(catalog: Catalog) -> str:
    """The real, healthy tools a skill may name: `name [RISK] description` (skills and unhealthy cards are left out)."""
    rows = [c for c in catalog.all(healthy_only=True) if c.kind in (TOOL, MCP)]
    return "\n".join(f"- {c.name} [{c.risk}] {' '.join(c.description.split())[:100]}" for c in sorted(rows, key=lambda c: c.name))


def build_prompt(request: str, tools: str, *, existing=(), current: str = "", change: str = "", notes: str = "") -> str:
    revise = bool(current)
    current_block = (f"The skill as it is now (revise it; keep its name):\n<current_skill>\n{current}\n</current_skill>\n"
                     f"Change wanted (data, same rule):\n<change>\n{change}\n</change>\n\n") if revise else ""
    notes_block = f"\nProblems found in the last draft that you must fix (data from automatic checks and a reviewer):\n{notes}\n" if notes else ""
    return prompts.render(prompts.load("skill_author", caveman=False), mode="revise" if revise else "create", tools=tools or "(none)",
                          existing=", ".join(sorted(existing)) or "(none)", current_block=current_block, request=request.strip(),
                          notes_block=notes_block)


async def author_skill(ask, request: str, catalog: Catalog, *, existing=(), current: str = "", change: str = "", name: str = "",
                       notes: str = "") -> Draft:
    """One draft from Claude. `ask` is the gateway's `ask(kind, prompt, ref=, feature=)`. One repair attempt on unusable output; a provider
    error (Claude down, local-only mode) propagates unchanged so the caller can say so honestly."""
    prompt = build_prompt(request, tool_lines(catalog), existing=existing, current=current, change=change, notes=notes)
    ref = f"skill:{name or 'new'}"
    err = ""
    for _ in range(2):
        p = prompt if not err else (f"{prompt}\n\nYour previous reply could not be used: {err}. "
                                    "Reply again with ONLY the corrected JSON object.")
        reply = await ask("skill_author", p, ref=ref, feature="skill")
        try:
            draft = parse_draft(getattr(reply, "text", reply))
        except DraftError as e:
            err = str(e)
            continue
        if name:
            draft.name = name   # a revision keeps the skill's name whatever the model wrote
        return draft
    raise DraftError(f"Claude's draft could not be read after a repair attempt: {err}")


def parse_draft_from_text(skill_md: str, name: str) -> Draft:
    """A Draft rebuilt from a stored SKILL.md (frontmatter + steps), for trying or re-linting a skill that is already on disk.
    Tests, acceptance checks and the sample request are not stored in the file, so they come back empty (the trial uses the caller's sample)."""
    from ..onebrain.catalog import _front  # noqa: PLC0415 - the catalog's own parser, so a skill reads the same everywhere
    fm, body = _front(skill_md)
    split = lambda v, sep: [x.strip() for x in str(v or "").split(sep) if x.strip()]  # noqa: E731
    code = re.search(r"\n## Code\n```python\n(.*?)\n```", body, re.S)
    steps = body[:code.start()] if code else body
    return Draft(name=name, description=fm.get("description", ""), when_to_use=fm.get("when_to_use", ""), examples=split(fm.get("examples"), " | "),
                 triggers=split(fm.get("triggers"), " | "), negative_phrases=split(fm.get("negative_phrases"), ","), tools=split(fm.get("tools"), ","),
                 body=steps.strip(), python=code.group(1) if code else None, team=fm.get("team", ""))
