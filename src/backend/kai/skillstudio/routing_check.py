"""PSK-15: does the candidate route correctly, and does adding it change nobody else's routing? Pure selector runs, no model call.

The candidate is overlaid on a copy of the catalog (`Catalog.with_candidate`), so a draft is pickable only inside the test."""
from dataclasses import dataclass, field

from ..onebrain.catalog import Catalog, skill_card_from_text
from ..onebrain.selector import Selector
from .author import Draft

SKILL_MIN = 1.0   # the same bar `Brain.SKILL_MIN` applies before a skill's playbook steers a run


@dataclass
class RoutingReport:
    positives: list[tuple[str, bool, str]] = field(default_factory=list)   # (prompt, ok, what was picked)
    negatives: list[tuple[str, bool, str]] = field(default_factory=list)
    regressions: list[tuple[str, str, str]] = field(default_factory=list)  # (probe, picked before, picked now = the candidate)
    probes: int = 0

    @property
    def positives_passed(self) -> int:
        return sum(1 for _, ok, _ in self.positives if ok)

    @property
    def negatives_passed(self) -> int:
        return sum(1 for _, ok, _ in self.negatives if ok)

    @property
    def ok(self) -> bool:
        return self.positives_passed == len(self.positives) and self.negatives_passed == len(self.negatives) and not self.regressions

    def failures(self) -> list[str]:
        out = [f"should pick this skill but picked {got or 'nothing'}: {p!r}" for p, ok, got in self.positives if not ok]
        out += [f"should NOT pick this skill but did: {p!r}" for p, ok, _ in self.negatives if not ok]
        out += [f"takes over a request that belongs to {was}: {p!r}" for p, was, _ in self.regressions]
        return out

    def notes(self) -> str:
        lines = [f"- [routing] {x}" for x in self.failures()]
        if any(not ok for _, ok, _ in self.negatives):
            lines.append("- [routing] hint: for a 'should NOT pick' prompt, add a short phrase from it to `negative_phrases` (a request containing that phrase "
                         "never picks this skill), or replace it with a clearly different negative prompt; do not just reword the description.")
        if any(not ok for _, ok, _ in self.positives):
            lines.append("- [routing] hint: for a 'should pick' prompt, put its key words in `examples` and make `triggers` match it; keep the description specific.")
        return "\n".join(lines)


def _top(sel: Selector, text: str):
    picks = sel.select(text, always_on=False).picks
    return picks[0] if picks else None


def probes_from(catalog: Catalog) -> dict[str, str]:
    """Requests whose owner is known: every healthy capability's own example phrases (and its triggers' obvious cases are covered by those)."""
    out = {}
    for c in catalog.all(healthy_only=True):
        for ex in c.examples:
            out.setdefault(ex, c.name)
    return out


def check_routing(draft: Draft, catalog: Catalog, embed=None, extra_probes: dict[str, str] | None = None) -> RoutingReport:
    cand = skill_card_from_text(draft.name, draft.to_skill_md())
    return check_card(cand, draft.positive, draft.negative, catalog, embed, extra_probes)


def check_card(cand, positive: list[str], negative: list[str], catalog: Catalog, embed=None, extra_probes: dict[str, str] | None = None) -> RoutingReport:
    """Is `cand` (any capability card: a skill, or an agent's `role:` card, PTM-70) picked for its positive requests, not for its negative ones, and does it take over nobody else's?"""
    me = cand.name
    with_c = Selector(catalog.with_candidate(cand, healthy=True), embed)
    base = Selector(catalog, embed)
    rep = RoutingReport()
    for p in positive:
        top = _top(with_c, p)
        rep.positives.append((p, top is not None and top.name == me and top.score >= SKILL_MIN, top.name if top else ""))
    for p in negative:
        top = _top(with_c, p)
        rep.negatives.append((p, top is None or top.name != me or top.score < SKILL_MIN, top.name if top else ""))
    probes = {**probes_from(catalog), **(extra_probes or {})}
    rep.probes = len(probes)
    for text, owner in probes.items():
        if owner == me:
            continue   # editing: the skill's own old examples are allowed to move
        was, now = _top(base, text), _top(with_c, text)
        if now is not None and now.name == me and (was is None or was.name != me):
            rep.regressions.append((text, was.name if was else owner, now.name))
    return rep
