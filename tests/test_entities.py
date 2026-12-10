"""PD-30 / DB-G1: entity extraction (L tier, validated, regex fallback), cortex_entity + alias table."""
import json
import re

from kai.entities import EntityStore, extract_entities, regex_entities
from kai.memory_cortex import MemoryCortex
from kai.store import Store


def good(text):
    return json.dumps({"entities": [{"name": "Meesho", "type": "org", "aliases": ["messo"]},
                                    {"name": "Anita", "type": "person", "aliases": []},
                                    {"name": "x", "type": "bogus", "aliases": []}]})


async def test_extract_validates_types_and_shape():
    async def ask(kind, prompt):
        return good(prompt)
    out = await extract_entities("Anita works at Meesho", ask)
    assert [(e["name"], e["type"]) for e in out] == [("Meesho", "org"), ("Anita", "person")]
    assert out[0]["aliases"] == ["messo"]


async def test_bad_json_twice_falls_back_to_regex():
    calls = []

    async def ask(kind, prompt):
        calls.append(kind)
        return "sorry, no json"
    out = await extract_entities("Met Anita Sharma about report.pdf on 2026-10-07", ask)
    assert len(calls) == 2
    names = {e["name"] for e in out}
    assert {"Anita Sharma", "report.pdf", "2026-10-07"} <= names
    assert {e["type"] for e in out if e["name"] == "report.pdf"} == {"file"}


async def test_one_bad_then_good_uses_model():
    seq = ["nope", good("")]

    async def ask(kind, prompt):
        return seq.pop(0)
    out = await extract_entities("Anita works at Meesho", ask)
    assert out[0]["name"] == "Meesho"


async def test_no_model_uses_regex():
    assert {e["name"] for e in await extract_entities("Call Bruno tomorrow", None)} == {"Bruno"}


def test_regex_skips_sentence_starters():
    assert [e["name"] for e in regex_entities("The report is ready. Today is fine.")] == []


def test_upsert_merges_by_alias_and_close_spelling(tmp_path):
    es = EntityStore(Store(tmp_path / "d.db"))
    a = es.upsert("Meesho", "org", ["messo"])
    assert es.upsert("messo", "org") == a              # alias exact
    assert es.upsert("Meeshoo", "org") == a            # near-identical spelling merges
    assert es.upsert("Mesho", "org") == a
    assert es.upsert("Pune", "place") != a
    assert es.get(a)["aliases"] == ["meeshoo", "mesho", "messo"] or set(es.get(a)["aliases"]) >= {"messo"}


def test_migrates_alias_of_rows_idempotently(tmp_path):
    st = Store(tmp_path / "d.db")
    cx = MemoryCortex(st)
    cx.remember_semantic("messo", "alias_of", "Meesho", "confirmed by the user in chat s1")
    es = EntityStore(st)
    assert es.migrate_alias_of(cx) == 1
    assert es.migrate_alias_of(cx) == 0
    assert es.find("messo")["name"] == "Meesho"
    assert es.upsert("messo", "org") == es.find("Meesho")["id"]


# ---------------------------------------------------------------- PD-31 linking
def sem(text):
    ws = set(re.findall(r"[a-z]+", text.lower()))
    concepts = [{"dog", "pet", "puppy", "bruno"}, {"boss", "manager", "anita"}, {"city", "pune"}]
    return "t", [1.0 if ws & c else 0.0 for c in concepts]


def test_link_exact_alias_and_token(tmp_path):
    es = EntityStore(Store(tmp_path / "d.db"))
    m = es.upsert("Meesho", "org", ["messo"])
    out = es.link("did messo send the invoice?")
    assert [(o["id"], o["match"], o["ambiguous"]) for o in out] == [(m, "alias", False)]


def test_ambiguous_first_name_returns_top_two_flagged(tmp_path):
    es = EntityStore(Store(tmp_path / "d.db"))
    a, b = es.upsert("Anita Sharma", "person"), es.upsert("Anita Rao", "person")
    es.upsert("Pune", "place")
    out = es.link("remind Anita about it")
    assert {o["id"] for o in out} == {a, b} and all(o["ambiguous"] for o in out) and len(out) == 2


def test_embedding_link_at_075(tmp_path):
    es = EntityStore(Store(tmp_path / "d.db"))
    d = es.upsert("Bruno", "other")
    es.upsert("Pune", "place")
    out = es.link("how is the puppy", embed=sem)
    assert [(o["id"], o["match"]) for o in out] == [(d, "embedding")]
    assert es.link("how is the weather", embed=sem) == []


def test_link_no_match_is_empty(tmp_path):
    es = EntityStore(Store(tmp_path / "d.db"))
    es.upsert("Meesho", "org")
    assert es.link("nothing relevant here") == []
