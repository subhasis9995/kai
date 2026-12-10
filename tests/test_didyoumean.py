"""One rule for the whole chat: a mistyped name gets "did you mean ...?", never "not found" / "I do not understand"."""
import pytest

from kai.audit import Audit
from kai.didyoumean import Suggesters, closest, phrase_ask
from kai.errors import NotFound
from kai.executor import Executor
from kai.grants import Grants
from kai.killswitch import KillSwitch
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import Risk, Tool, ToolRegistry

NAMES = ["Reliance Industries", "Tata Motors", "Kafka learning note", "Resume 2024.pdf", "Docker course"]


@pytest.mark.parametrize("typed,want", [("reliancee", "Reliance Industries"), ("tata motrs", "Tata Motors"), ("kafak note", "Kafka learning note"),
                                        ("resum", "Resume 2024.pdf"), ("dockr", "Docker course"), ("RELIANCE", "Reliance Industries")])
def test_a_typo_finds_the_intended_name(typed, want):
    assert closest(typed, NAMES)[0] == want


@pytest.mark.parametrize("typed", ["Tata Motors", "tata  motors", "zzzzqq", "purple elephant"])
def test_an_exact_or_unrelated_text_asks_nothing(typed):
    assert closest(typed, NAMES) == []


def test_the_question_is_a_suggestion_not_a_refusal():
    q = phrase_ask("reliancee", ["Reliance Industries"])
    assert "Did you mean **Reliance Industries**" in q and "not understand" not in q


def _stack(tmp_path, names):
    st = Store(tmp_path / "d.db")
    audit = Audit(st)
    reg = ToolRegistry()

    async def thread_get(key):
        raise NotFound(f"no thread {key!r}")
    from pydantic import BaseModel

    class A(BaseModel):
        key: str
    reg.register(Tool("thread_get", "Show a thread.", A, Risk.READ, thread_get))
    ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st, audit), KillSwitch(st))
    sg = Suggesters()
    sg.register("thread", lambda: names)
    sg.bind("thread_get", "thread")
    ex.suggest = sg
    return ex


async def test_a_failed_lookup_tells_the_model_the_close_names(tmp_path):
    ex = _stack(tmp_path, ["Kafka learning note", "Rust goal"])
    res = await ex.execute("thread_get", {"key": "kafak note"}, ctx=Ctx(actor="user", user_text="open kafak note"))
    assert res.status == "error" and "Close matches" in res.reason and "Kafka learning note" in res.reason and "Did you mean" in res.reason


async def test_nothing_close_leaves_the_plain_error(tmp_path):
    ex = _stack(tmp_path, ["Kafka learning note"])
    res = await ex.execute("thread_get", {"key": "purple elephant"}, ctx=Ctx(actor="user", user_text="x"))
    assert res.status == "error" and "Close matches" not in res.reason


async def test_a_broken_name_source_never_breaks_the_error(tmp_path):
    ex = _stack(tmp_path, [])
    ex.suggest.register("thread", lambda: 1 / 0)
    res = await ex.execute("thread_get", {"key": "kafak"}, ctx=Ctx(actor="user", user_text="x"))
    assert res.status == "error" and "no thread" in res.reason



class _Names:
    def list(self, *a, **k):
        return []


def test_every_tool_that_looks_something_up_by_a_typed_name_has_a_name_source():
    """A new lookup tool must be added to `build_suggesters` (and here), or a typo in it ends in a bare "not found"."""
    from kai.services import build_suggesters

    class Svc:
        threads, study, documents = _Names(), _Names(), _Names()
    sg = build_suggesters(Svc())
    must = {"thread_get": "thread", "thread_update": "thread", "study_open": "course", "doc_list": "doc", "doc_read_text": "doc", "search_docs": "doc"}
    for tool, kind in must.items():
        assert kind in sg.kinds(tool), f"{tool} has no {kind} name source"


# ---- a term nothing knows, next to parts that worked (the reported VMAB / BMAD chat) ---------------------------------------

def _tree(*, first="done", second="empty"):
    from kai.planner import Node, Tree
    return Tree("compare", [Node("n1", "what is state-driven development", status=first, finding="SDD models states [1]"),
                            Node("n2", "what is VMAB", status=second, finding="")])


def _decomposer(reply="", names=()):
    from kai.decompose import Decomposer

    async def ask(kind, prompt, *, tier="local", **kw):
        return reply
    d = Decomposer(None, None, None)
    d.ask = ask
    d.names_fn = lambda: list(names)
    return d


def test_a_scrambled_acronym_matches_the_name_it_was_meant_for():
    assert closest("VMAB", ["BMAD", "Docker course"]) == ["BMAD"]


async def test_an_unknown_term_is_asked_about_not_printed_as_no_result():
    out = await _decomposer(names=["BMAD"])._unknown_term(_tree(), "difference of state driven, VMAB and intent driven")
    assert out["typo"] == "VMAB" and out["corrected"] == "BMAD" and "Did you mean **BMAD**" in out["text"] and "SDD models states" in out["text"]


async def test_with_no_known_name_the_model_may_guess_and_the_user_confirms():
    out = await _decomposer(reply='{"guess": "BMAD method"}')._unknown_term(_tree(), "x VMAB y")
    assert out["corrected"] == "BMAD method" and "Did you mean" in out["text"]


async def test_with_no_guess_at_all_it_asks_what_the_term_is():
    out = await _decomposer(reply='{"guess": ""}')._unknown_term(_tree(), "x VMAB y")
    assert out["corrected"] == "" and "What is VMAB" in out["text"]


async def test_nothing_is_asked_when_everything_worked_or_everything_failed():
    d = _decomposer(names=["BMAD"])
    assert await d._unknown_term(_tree(second="done"), "q") is None
    assert await d._unknown_term(_tree(first="empty"), "q") is None   # a search outage, not a typo


async def test_yes_replays_the_original_question_with_the_corrected_term(tmp_path):
    from kai.chat import ChatEngine
    eng = ChatEngine(Store(tmp_path / "t.db"), llm=None, search=None)
    pend = {"typo": "VMAB", "corrected": "BMAD", "text": "difference of state driven, VMAB and intent driven"}
    assert await eng._resume_term_confirm(pend, "yes", "s1") == {"type": "_replay", "text": "difference of state driven, BMAD and intent driven"}
    explained = await eng._resume_term_confirm(pend, "it is the Breakthrough Method", "s1")
    assert "VMAB means it is the Breakthrough Method" in explained["text"]
