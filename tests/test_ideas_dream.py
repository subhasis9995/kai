"""PC-18: _parse_dream_ideas helper test."""
from __future__ import annotations


def _parse_dream_ideas(proposals):
    """Mirror of the lambda in automation/service.py."""
    return [
        {
            "title": p["title"].strip(),
            "body": (p.get("hypothesis", "") + ("\n\n**Expected Impact:** " + p.get("impact", "") if p.get("impact") else "")).strip(),
            "kind": "memory",
            "evidence": [],
            "dedupe": f"dream:{p['title'].strip()[:80]}",
        }
        for p in (proposals or [])
        if isinstance(p, dict) and "title" in p
    ]


def test_dream_idea_source_parse():
    proposals = [{"title": "Speed up builds", "hypothesis": "Use caching", "impact": "50% faster"}]
    out = _parse_dream_ideas(proposals)
    assert len(out) == 1
    idea = out[0]
    assert idea["kind"] == "memory"
    assert idea["dedupe"].startswith("dream:")
    assert "Speed up builds" in idea["title"]
    assert "Use caching" in idea["body"]
    assert "50% faster" in idea["body"]


def test_dream_idea_source_parse_no_impact():
    proposals = [{"title": "Refactor module", "hypothesis": "Cleaner code"}]
    out = _parse_dream_ideas(proposals)
    assert out[0]["body"] == "Cleaner code"
    assert "Expected Impact" not in out[0]["body"]


def test_dream_idea_source_parse_empty():
    assert _parse_dream_ideas([]) == []
    assert _parse_dream_ideas(None) == []


def test_dream_idea_source_parse_skips_invalid():
    proposals = [{"no_title": "bad"}, {"title": "Good one", "hypothesis": "ok"}]
    out = _parse_dream_ideas(proposals)
    assert len(out) == 1
    assert out[0]["title"] == "Good one"
