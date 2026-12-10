"""PNT-05 / PTR-22: OneBrain routing tests for the thread_capture and thread_list capabilities (notes and goals are one thing)."""

from pathlib import Path

from kai.onebrain import routing_eval as R
from kai.onebrain.catalog import Catalog
from kai.onebrain.request import Request, parse_hints
from kai.onebrain.selector import Selector

GOLDEN = Path("tests/golden/routing_notes.jsonl")


def test_notes_cards_present():
    cat = Catalog.build()
    c_add = cat.get("thread_capture")
    assert c_add is not None
    assert c_add.risk == "WRITE_LOCAL"
    c_list = cat.get("thread_list")
    assert c_list is not None
    assert c_list.risk == "READ"


def test_thread_is_the_only_slash_word_for_notes_and_goals():
    text, hints, mode, word = parse_hints("/thread Read KIP-429")
    assert (text, hints, mode, word) == ("Read KIP-429", ("thread_capture",), "", "thread")
    req = Request.from_text("/thread My note")
    assert req.origin == "slash" and req.hints == ("thread_capture",) and req.text == "My note"
    for old in ("/note x", "/notes", "/goal x", "/goals", "/plan x"):      # PTR-23: plain text now, never a hint
        assert parse_hints(old)[1] == ()


def test_notes_golden_routing():
    rows = R.load(GOLDEN)
    assert len(rows) >= 8
    sel = Selector(Catalog.build())
    for r in rows:
        req = Request.from_text(r["text"])
        res = sel.select(req.text, hints=req.hints)
        expected = r["expect"][0]
        picks = [c.name for c in res.picks[:3]]
        assert res.top == expected or expected in picks, f"Failed for {r['text']}, got {res.top}"
