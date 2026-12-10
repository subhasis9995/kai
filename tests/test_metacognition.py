import json
from unittest.mock import MagicMock

from kai.metacognition import CriticVerdict, MetacognitiveCritic


def test_metacognitive_critic_heuristics_high_confidence():
    critic = MetacognitiveCritic()
    query = "What is Python?"
    draft = "Python is a high-level programming language created by Guido van Rossum."
    evidence = [
        {"title": "Python Overview", "snippet": "Python is a high-level programming language created by Guido van Rossum in 1991."}
    ]

    verdict = critic.evaluate(query, draft, evidence=evidence)
    assert isinstance(verdict, CriticVerdict)
    assert verdict.approved is True
    assert verdict.uncertainty < 0.3
    assert not verdict.hallucination_detected


def test_metacognitive_critic_detects_unverified_speculation():
    critic = MetacognitiveCritic()
    query = "When is the next iPhone releasing?"
    # Draft with heavy uncertainty and speculative language
    draft = "Maybe it will probably be released in October, I think, but nobody really knows for sure."

    verdict = critic.evaluate(query, draft, evidence=[])
    assert verdict.uncertainty > 0.4
    assert len(verdict.unverified_claims) >= 1


def test_metacognitive_critic_with_llm_refinement():
    mock_llm = MagicMock()
    mock_llm.return_value = json.dumps({
        "approved": True,
        "uncertainty": 0.15,
        "critique": "Solid grounding with clear sources.",
        "hallucination_detected": False,
        "unverified_claims": [],
        "refined_text": "Python was created by Guido van Rossum in 1991."
    })

    critic = MetacognitiveCritic(llm=mock_llm)
    verdict = critic.evaluate(
        query="Who created Python?",
        draft="Guido created Python.",
        evidence=[{"title": "Python History", "snippet": "Guido van Rossum created Python in 1991."}]
    )

    assert verdict.approved is True
    assert verdict.uncertainty == 0.15
    assert verdict.refined_text == "Python was created by Guido van Rossum in 1991."
    mock_llm.assert_called_once()


def test_critic_prompt_carries_the_real_date_and_forbids_commentary_in_refined_text():
    """PF-01: a 4B critic with no date called 'October 2026' invalid and shipped its own notes as the answer."""
    seen = []
    c = MetacognitiveCritic(llm=lambda kind, prompt: seen.append((kind, prompt)) or '{"approved": true, "uncertainty": 0.1}')
    c.evaluate("price today?", "Rs 5")
    kind, prompt = seen[0]
    assert kind == "critique" and "Today is 20" in prompt and "training data" in prompt
    assert "never contain commentary" in prompt


def test_critic_sees_newest_non_error_evidence_each_cut_and_total_capped():
    """AG-4: oldest-first `evidence[:6]` hid the late fetches; `[:300]` cut only `text`, never `snippet`."""
    seen = []
    c = MetacognitiveCritic(llm=lambda kind, prompt: seen.append(prompt) or '{"approved": true, "uncertainty": 0.1}')
    ev = [{"title": "tool result", "snippet": f"old page {i} " + "x" * 5000} for i in range(8)]
    ev += [{"title": "tool result", "snippet": "ERROR: provider down"},
           {"title": "tool result", "snippet": "already done above (step 2); use that result"},
           {"title": "tool result", "snippet": "newest fetch: price is 42"}]
    c.evaluate("q", "42", ev)
    prompt = seen[0]
    assert "newest fetch: price is 42" in prompt
    assert "ERROR: provider down" not in prompt and "already done above" not in prompt
    assert "x" * 700 not in prompt                     # each item cut to ~600 chars
    assert len(prompt) < 3600 + 2000                    # evidence total capped


def test_empty_refined_text_is_none_so_the_caveat_branch_runs():
    c = MetacognitiveCritic(llm=lambda k, p: '{"approved": false, "uncertainty": 0.9, "critique": "thin", "refined_text": ""}')
    assert c.evaluate("q", "draft").refined_text is None
    assert MetacognitiveCritic().evaluate("q", "Maybe 2024, I think").refined_text is None


def test_critic_json_with_prose_braces_still_parses():
    c = MetacognitiveCritic(llm=lambda k, p: 'Note {not json}. {"approved": true, "uncertainty": 0.2} trailing {x}')
    assert c.evaluate("q", "d").uncertainty == 0.2


def test_no_tool_use_skips_the_llm_critic():
    calls = []
    c = MetacognitiveCritic(llm=lambda k, p: calls.append(p) or '{"approved": true, "uncertainty": 0.1}')
    v = c.evaluate("q", "Paris is the capital of France.", [], used_tools=False)
    assert calls == [] and v.approved
