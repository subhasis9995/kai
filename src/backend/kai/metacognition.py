"""Metacognition & Consciousness Oversight (Phase 4 / P33-01).

Implements epistemic uncertainty estimation and a pre-output self-critique pass:
1. Epistemic Uncertainty Estimation: Measures model certainty / doubt using linguistic hedges and grounding corroboration.
2. Hallucination Detection: Verifies that assertions in draft outputs are anchored in provided evidence.
3. Pre-Output Self-Critique: Refines or adds disclaimers to fragile claims before presenting to the user.
"""
import logging
import re
from dataclasses import dataclass, field

from .freshness import today_line
from .jsonx import first_json_object

log = logging.getLogger("kai.metacognition")

_HEDGES = re.compile(
    r"\b(maybe|perhaps|probably|i think|i believe|nobody knows|unclear|could be|not sure|not certain|uncertain|guess)\b",
    re.I
)

_FACT_MARKERS = re.compile(r"\b(\d{4}|\d+%\s*|\$\d+|€\d+|₹\d+)\b")


@dataclass
class CriticVerdict:
    approved: bool
    uncertainty: float  # 0.0 (fully certain) to 1.0 (completely uncertain)
    critique: str = ""
    hallucination_detected: bool = False
    unverified_claims: list[str] = field(default_factory=list)
    refined_text: str | None = None


def _clean_json(text: str) -> dict | None:
    """AG-14: the first JSON object that looks like a verdict (a greedy `{.*}` swallowed prose braces and second objects)."""
    return first_json_object(text, predicate=lambda d: "approved" in d or "uncertainty" in d)


# AG-4: what the critic may see as evidence. Tool errors, denials, dedupe notes and scratch acks prove nothing.
EVIDENCE_EACH = 600
EVIDENCE_TOTAL = 3600   # ~900 tokens: the critic runs on the local tier (8192-token window) with the draft beside it
_NOT_EVIDENCE = ("ERROR", "DENIED", "REVIEW_REQUIRED", "UNCERTAIN_WRITE", "already done", "Noted.", "Note ignored",
                 "Nothing to promote", "Promoted to memory")


def _evidence_text(e: dict) -> str:
    return str(e.get("snippet") or e.get("text") or "").strip()


def select_evidence(evidence: list[dict], each: int = EVIDENCE_EACH, total: int = EVIDENCE_TOTAL) -> list[str]:
    """Newest first (callers pass evidence in run order), non-error only, each cut to `each` chars, `total` capped.
    The newest fetches are what a long run's answer rests on; the oldest are often superseded."""
    out, used = [], 0
    for e in reversed(evidence or []):
        body = _evidence_text(e)
        if not body or body.startswith(_NOT_EVIDENCE):
            continue
        line = f"- {str(e.get('title', '') or '')[:80]}: {body[:each]}"
        if used + len(line) > total:
            break
        out.append(line)
        used += len(line) + 1
    return out


class MetacognitiveCritic:
    def __init__(self, llm=None, max_acceptable_uncertainty: float = 0.6):
        self.llm = llm
        self.max_uncertainty = max_acceptable_uncertainty

    def evaluate(self, query: str, draft_text: str = "", evidence: list[dict] | None = None,
                 draft: str | None = None, used_tools: bool = True) -> CriticVerdict:
        """Evaluate a draft answer for epistemic uncertainty, factual grounding, and quality.

        `evidence` is in run order (oldest first); the critic is shown the newest non-error items (AG-4).
        `used_tools=False` (a stable answer that called no tool, so there is nothing to check it against) skips the
        LLM pass: a small local critic flags plain facts as unverified and buys reruns for nothing."""
        evidence = evidence or []
        draft = (draft or draft_text or "").strip()

        # If LLM is available, perform deliberative critique pass
        if self.llm is not None and used_tools:
            ev_str = "\n".join(select_evidence(evidence))
            prompt = (
                f"{today_line()}\n"
                f"Critique this candidate response. Judge dates against the date above, never against your training data. "
                f"If the draft states a price, rate, score or other live fact that the evidence does not show, mark it unverified.\n"
                f"Query: {query}\n"
                f"Draft Answer: {draft}\n"
                f"Evidence Sources:\n{ev_str or '(none provided)'}\n\n"
                f"Evaluate accuracy, epistemic uncertainty (0.0 to 1.0), and check for hallucinations.\n"
                f"Return JSON strictly:\n"
                f"{{\n"
                f'  "approved": true|false,\n'
                f'  "uncertainty": 0.1,\n'
                f'  "critique": "...",\n'
                f'  "hallucination_detected": false,\n'
                f'  "unverified_claims": [],\n'
                f'  "refined_text": "..."\n'
                f"}}\n"
                f"refined_text is the corrected answer addressed to the user, or an empty string. It must never contain "
                f"commentary, review notes or mentions of the draft."
            )

            try:
                raw = self.llm("critique", prompt)
                data = _clean_json(raw)
                if data and "approved" in data and "uncertainty" in data:
                    return CriticVerdict(
                        approved=bool(data.get("approved", True)),
                        uncertainty=float(data.get("uncertainty", 0.2)),
                        critique=str(data.get("critique", "")),
                        hallucination_detected=bool(data.get("hallucination_detected", False)),
                        unverified_claims=[str(c) for c in data.get("unverified_claims", [])],
                        # AG-4: None (not the draft) when the critic gave no rewrite, so the caller can add a caveat
                        refined_text=str(data.get("refined_text") or "").strip() or None,
                    )
            except Exception as e:
                log.warning("LLM critique pass failed, falling back to heuristics: %s", e)

        # Heuristic Rule-Based Critique
        return self._heuristic_critique(query, draft, evidence)

    def _heuristic_critique(self, query: str, draft: str, evidence: list[dict]) -> CriticVerdict:
        if not draft:
            return CriticVerdict(approved=False, uncertainty=1.0, critique="Empty draft.")

        hedge_matches = _HEDGES.findall(draft)
        uncertainty = 0.1

        # Uncertainty increases with each hedge marker
        if hedge_matches:
            uncertainty += min(0.6, len(hedge_matches) * 0.15)

        unverified = []
        if hedge_matches:
            unverified.append(f"Contains {len(hedge_matches)} epistemic hedges: {', '.join(set(hedge_matches))}")

        # Check evidence grounding if evidence is provided
        hallucination = False
        if evidence:
            ev_combined = " ".join(
                f"{e.get('title', '')} {e.get('snippet', '')} {e.get('text', '')}"
                for e in evidence
            ).lower()

            draft_facts = _FACT_MARKERS.findall(draft)
            for f in draft_facts:
                if f.lower() not in ev_combined:
                    unverified.append(f"Fact '{f}' not found in provided evidence.")
                    uncertainty += 0.2

            if uncertainty >= 0.7:
                hallucination = True
        else:
            # No evidence provided for factual query
            if _FACT_MARKERS.search(draft):
                uncertainty += 0.1

        uncertainty = max(0.0, min(1.0, uncertainty))
        approved = uncertainty <= self.max_uncertainty and not hallucination

        return CriticVerdict(
            approved=approved,
            uncertainty=round(uncertainty, 2),
            critique="Draft verified through heuristic checks." if approved else "High epistemic uncertainty detected.",
            hallucination_detected=hallucination,
            unverified_claims=unverified,
            refined_text=None,   # AG-4: heuristics never rewrite; None lets the caller append the caveat
        )
