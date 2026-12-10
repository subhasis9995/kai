"""Golden routing set (PO-01, SPEC-onebrain OB-3)."""
import re
from pathlib import Path

from kai.onebrain import routing_eval as R

SRC = Path(__file__).resolve().parents[1] / "src" / "backend" / "kai"


def _source_strings() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in SRC.rglob("*.py"))


def test_golden_set_shape():
    rows = R.load()
    assert len(rows) >= 60
    assert len({r["id"] for r in rows}) == len(rows)
    for r in rows:
        assert r["text"].strip() and r["lang"] in ("en", "bn") and r["form"] in ("plain", "slash"), r
        assert r["expect"] and all(isinstance(c, str) for c in r["expect"]), r
        assert (r["form"] == "slash") == r["text"].startswith("/"), r
    langs = {r["lang"] for r in rows}
    assert langs == {"en", "bn"}
    assert sum(r["lang"] == "bn" for r in rows) >= 10


def test_every_expected_capability_exists():
    """A name in the golden set is a real registry tool (its name is a string literal in the source) or a catalog pseudo capability."""
    src = _source_strings()
    names = {c for r in R.load() for c in r["expect"]}
    missing = sorted(c for c in names - R.PSEUDO if not re.search(rf"[\"']{re.escape(c)}[\"']", src))
    assert not missing, missing


def test_every_slash_row_has_a_plain_twin():
    """OB-10: a slash hint and the same request in plain words reach the same capability."""
    rows = R.load()
    plain = {c for r in rows if r["form"] == "plain" for c in r["expect"]}
    for r in rows:
        if r["form"] == "slash":
            assert set(r["expect"]) & plain, r


def test_score_counts_top1_topk_and_groups():
    rows = [{"id": "a", "text": "x", "lang": "en", "form": "plain", "expect": ["t1"]},
            {"id": "b", "text": "y", "lang": "bn", "form": "plain", "expect": ["t2"]},
            {"id": "c", "text": "/z", "lang": "en", "form": "slash", "expect": ["t3"]}]
    pick = {"x": ["t1"], "y": ["t9", "t2"], "/z": []}
    s = R.score(lambda t: pick[t], rows, k=2)
    assert s["all"] == {"n": 3, "top1": 0.333, "topk": 0.667}
    assert s["lang:bn"] == {"n": 1, "top1": 0.0, "topk": 1.0}
    assert [m["id"] for m in s["misses"]] == ["b", "c"]
    assert s["passed"] is False


def test_selector_crash_is_a_miss():
    rows = [{"id": "a", "text": "x", "lang": "en", "form": "plain", "expect": ["t1"]}]

    def boom(_):
        raise RuntimeError("down")

    s = R.score(boom, rows)
    assert s["all"]["top1"] == 0.0 and s["misses"][0]["got"] == ["error:RuntimeError"]


def test_baseline_today_routes_only_slash_commands():
    """Recorded baseline (2026-10-09): every slash row routes, no plain row does - plain words depend on the model's luck.
    PO-13's selector must lift plain rows to the pass bar."""
    s = R.score(R.slash_baseline, R.load())
    assert s["form:slash"]["top1"] == 1.0
    assert s["form:plain"]["topk"] == 0.0
    assert s["passed"] is False
    assert any(m["text"] == "can you do a stock analysis of Reliance" for m in s["misses"])
