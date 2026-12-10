"""PSK-14: an independent Claude review of a draft (fresh context: the request, the draft and the lint report, nothing else), and the
bounded loop author -> lint -> review -> revise. Lint errors are fixed before a review is paid for; an unreadable review is never a pass;
when the rounds run out the remaining problems are returned for the user to see, never hidden."""
from dataclasses import dataclass, field

from .. import prompts
from ..jsonx import first_json_object
from ..onebrain.catalog import Catalog
from .author import Draft, author_skill
from .lint import LintReport, lint

MAX_ROUNDS = 2   # revisions after the first draft (the build track's "3 revisions" rule, one fewer: a skill is small)


@dataclass
class Review:
    verdict: str = "fail"
    unmet_requirements: list[str] = field(default_factory=list)
    ambiguities: list[str] = field(default_factory=list)
    risky_steps: list[str] = field(default_factory=list)
    suggested_fixes: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def passed(self) -> bool:
        return self.verdict == "pass" and not self.unmet_requirements and not self.error

    def notes(self) -> str:
        if self.error:
            return f"- the review could not be read: {self.error}"
        rows = [("unmet requirement", self.unmet_requirements), ("ambiguous", self.ambiguities), ("risky step", self.risky_steps),
                ("fix", self.suggested_fixes)]
        return "\n".join(f"- [{label}] {x}" for label, xs in rows for x in xs)


@dataclass
class Result:
    draft: Draft
    lint: LintReport
    review: Review | None
    rounds: int
    resolved: bool

    def issues(self) -> str:
        parts = [self.lint.notes()] if self.lint.findings else []
        if self.review is not None and not self.review.passed:
            parts.append(self.review.notes())
        return "\n".join(p for p in parts if p)


def _strs(d: dict, key: str) -> list[str]:
    v = d.get(key)
    return [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []


def parse_review(text: str) -> Review:
    d = first_json_object(text or "", lambda x: "verdict" in x)
    if d is None:
        raise ValueError("not a JSON object with a verdict")
    verdict = str(d.get("verdict", "")).strip().lower()
    if verdict not in ("pass", "fail"):
        raise ValueError("verdict must be pass or fail")
    return Review(verdict, _strs(d, "unmet_requirements"), _strs(d, "ambiguities"), _strs(d, "risky_steps"), _strs(d, "suggested_fixes"))


async def review_skill(ask, request: str, draft: Draft, lint_text: str) -> Review:
    prompt = prompts.render(prompts.load("skill_review", caveman=False), lint=lint_text or "(no findings)", request=request.strip(),
                            draft=draft.to_skill_md())
    err = ""
    for _ in range(2):
        p = prompt if not err else f"{prompt}\n\nYour previous reply could not be used: {err}. Reply again with ONLY the JSON object."
        reply = await ask("skill_review", p, ref=f"skill:{draft.name}", feature="skill")
        try:
            return parse_review(getattr(reply, "text", reply))
        except ValueError as e:
            err = str(e)
    return Review(error=f"{err} (after a repair attempt)")


async def author_with_review(ask, request: str, catalog: Catalog, *, existing: dict[str, str] | None = None, current: str = "",
                             change: str = "", name: str = "", notes: str = "", max_rounds: int = MAX_ROUNDS, teams=None) -> Result:
    existing = existing or {}
    editing = bool(current)
    draft = await author_skill(ask, request, catalog, existing=list(existing), current=current, change=change, name=name, notes=notes)
    rounds = 0
    while True:
        rep = lint(draft, catalog, existing=existing, editing=editing, teams=teams)
        review = None
        if rep.ok:
            review = await review_skill(ask, request, draft, rep.notes())
            if review.passed:
                return Result(draft, rep, review, rounds, True)
        if rounds >= max_rounds:
            return Result(draft, rep, review, rounds, False)
        notes = "\n".join(x for x in (rep.notes(), review.notes() if review else "") if x)
        rounds += 1
        draft = await author_skill(ask, request, catalog, existing=list(existing), current=draft.to_skill_md(),
                                   change="fix the problems listed below; keep everything else", name=draft.name if (editing or name) else "",
                                   notes=notes)
