"""Brain evals (DB-L5): a fixed scenario set - recall, entity linking, contradiction handling, ranking, plan quality - run on
a schedule (04:00) and from the CLI (`python -m kai.brain_eval`). Scenarios use their own throw-away store and a built-in
deterministic embedder, so a score moves only when the CODE changes. Scores are stored; a drop of more than 5 points in any
scenario (or the total) against the previous run raises ONE card per day."""
import asyncio
import datetime
import json
import re
import sys
import tempfile
from pathlib import Path

from pydantic import BaseModel

from .agent_loop import Act, Final, ScriptedModel
from .audit import Audit
from .brain import Brain
from .cards import CardStore
from .cognition import Cognition
from .entities import EntityStore
from .executive import Item, rank
from .executor import Executor
from .grants import Grants
from .killswitch import KillSwitch
from .memory import MemoryStore
from .memory_cortex import MemoryCortex
from .metacognition import CriticVerdict
from .planning import PlanFlow
from .receipts import Receipts
from .reviews import Reviews
from .runs import RunStore
from .store import Store, dbcall
from .tools_registry import Risk, Tool, ToolRegistry

TOLERANCE = 5.0
SCHEMA = "create table if not exists brain_eval(id integer primary key autoincrement, ts text not null, day text not null, scores text not null);"
_CONCEPTS = [{"live", "home", "city", "pune"}, {"dark", "night", "theme", "appearance"}, {"coffee", "caffeinated", "drink"},
             {"spanish", "foreign", "language", "studying", "learning"}, {"dog", "pet", "puppy", "bruno"},
             {"backend", "engineer", "developer", "occupation", "software"}, {"wife", "spouse", "anita"}, {"honda", "automobile", "vehicle", "car"}]
_MEMORIES = ["User lives in Pune", "User prefers dark mode", "User drinks black coffee", "User is learning Spanish", "User's dog is named Bruno",
             "User works as a backend engineer", "User's wife is called Anita", "User drives a red Honda car"]
_QUERIES = [("where does the user live", "Pune"), ("dark mode", "dark mode"), ("morning coffee", "coffee"), ("learning Spanish", "Spanish"),
            ("which city is home", "Pune"), ("night theme appearance", "dark mode"), ("pet puppy", "Bruno"), ("spouse", "Anita"),
            ("occupation software developer", "backend"), ("automobile vehicle", "Honda")]


def _embed(text):
    ws = set(re.findall(r"[a-z]+", text.lower()))
    return "eval:8", [1.0 if ws & c else 0.0 for c in _CONCEPTS]


def _pct(passed, total) -> float:
    return round(100.0 * passed / total, 1) if total else 0.0


def _brain(st):
    ms, cx, es = MemoryStore(st, embed=_embed), MemoryCortex(st), EntityStore(st)
    return ms, cx, es, Brain(ms, cx, _embed, entities=es)


def _recall():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        st = Store(Path(d) / "e.db")
        ms, _, _, b = _brain(st)
        for m in _MEMORIES:
            ms.add(m, "fact")
        ok = sum(any(want.lower() in g["text"].lower() for g in b.recall(q, k=3, min_sim=0.01)) for q, want in _QUERIES)
        return _pct(ok, len(_QUERIES))


# AG-19: paraphrase-only questions - no word in common with the memory, only meaning. Scored through the production gate
# (memory_gate.select), not a raw recall with min_sim near 0, so a score scale that suppresses paraphrases shows up here.
_PARAPHRASES = [("caffeinated drink", ["coffee"]), ("which pet, spouse and vehicle do i have", ["Bruno", "Anita", "Honda"]),
                ("my occupation and my home city", ["backend", "Pune"]), ("studying a foreign language at night", ["Spanish"])]


def _paraphrase():
    from . import memory_gate  # noqa: PLC0415
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        st = Store(Path(d) / "e.db")
        ms, _, _, b = _brain(st)
        for m in _MEMORIES:
            ms.add(m, "fact")
        ok = total = 0
        for q, wants in _PARAPHRASES:
            kept = memory_gate.select(b.recall(q, k=10, min_sim=0.0, reinforce=False), degraded=False)
            for want in wants:
                total += 1
                ok += any(want.lower() in g["text"].lower() for g in kept)
        return _pct(ok, total)


def _entity_link():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        es = EntityStore(Store(Path(d) / "e.db"))
        mee = es.upsert("Meesho", "org", ["messo"])
        a, b = es.upsert("Anita Sharma", "person"), es.upsert("Anita Rao", "person")
        es.upsert("Bruno", "other")
        checks = [
            [x["id"] for x in es.link("did messo send the invoice")] == [mee],
            {x["id"] for x in es.link("remind Anita")} == {a, b} and all(x["ambiguous"] for x in es.link("remind Anita")),
            es.link("nothing relevant at all") == [],
            es.upsert("Meeshoo", "org") == mee,
        ]
        return _pct(sum(checks), len(checks))


def _contradiction():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        st = Store(Path(d) / "e.db")
        _, cx, _, b = _brain(st)
        cx.remember_semantic("user", "theme", "dark")
        cx.remember_semantic("user", "theme", "light")
        texts = [g["text"] for g in b.recall("user theme appearance", k=10, min_sim=0.0)]
        checks = ["user theme dark" not in texts, any("light" in t for t in texts), [h["object"] for h in b.history("user", "theme")] == ["dark", "light"]]
        return _pct(sum(checks), len(checks))


def _ranking():
    now = datetime.datetime(2026, 10, 7, 9, 0, tzinfo=datetime.UTC)
    soon = (now + datetime.timedelta(hours=20)).isoformat()
    items = [Item("idea", "3", "idea", importance=0.3, effort=3), Item("task", "2", "bill", due=soon, importance=0.7, effort=0.5),
             Item("goal", "1", "goal", importance=0.9, progress=0.4, stalled_days=9)]
    order = [i.ref for i in rank(items, now)]
    base, long_ = Item("task", "a", "x", importance=0.7, effort=1), Item("task", "a", "x", importance=0.7, effort=4)
    checks = [order == ["2", "1", "3"], rank([long_], now)[0].score < rank([base], now)[0].score, all(i.reason for i in rank(items, now))]
    return _pct(sum(checks), len(checks))


def _plan_quality():
    script = {"plan": [json.dumps({"steps": [{"title": "Do it"}]}), json.dumps({"steps": [{"title": "a"}, {"title": "b"}, {"title": "c"}]})],
              "plan_critic": [json.dumps({"ok": False, "issues": ["vague"]}), json.dumps({"ok": False, "issues": ["x"]})]}
    ran, asked = [], []

    class Cog:
        async def run(self, goal, history=None, **kw):
            ran.append(goal)
            raise AssertionError("must not run before approval")

    async def ask(kind, prompt):
        asked.append(kind)
        return script[kind].pop(0)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        flow = PlanFlow(RunStore(Store(Path(d) / "e.db")), Cog(), ask)
        p = asyncio.run(flow.propose("organise the quarterly filing"))
        run = flow.runs.get(p["run_id"])
        checks = [p["revised"] is True and len(p["steps"]) == 3, asked == ["plan", "plan_critic", "plan"], run["status"] == "awaiting_plan" and ran == []]
        return _pct(sum(checks), len(checks))


def _freshness():
    """PF-32: a live question answered from memory is overridden by a fetch, critic notes never replace the answer, and with no
    fetch possible the brain says so instead of guessing."""
    class Q(BaseModel):
        q: str = ""

    class Critic:
        def evaluate(self, query, draft_text="", evidence=None, draft=None):
            return CriticVerdict(approved=True, uncertainty=0.1, critique="ok", hallucination_detected=False)

    def brain(d, model):
        st = Store(Path(d) / "f.db")
        audit, reg = Audit(st), ToolRegistry()
        reg.register(Tool("web_search", "search", Q, Risk.READ, lambda q: "[1] HDFC Bank (https://finance.example/h) - Rs 1,000.50"))
        ex = Executor(reg, Reviews(st, audit), Receipts(st), audit, Grants(st), KillSwitch(st))
        return Cognition(reg, ex, llm=None, critic=Critic(), model_factory=lambda: model)

    goal = "what is todays hdfc stck share price?"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        a = (brain(d, ScriptedModel([Final("about Rs 700"), Act("web_search", {"q": "hdfc"}), Final("HDFC Bank is Rs 1,000.50 today.")])).run(goal))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        b = (brain(d, ScriptedModel([Final("700"), Final("700"), Final("700")])).run(goal))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        c = (brain(d, ScriptedModel([Final("recursion calls itself")])).run("explain recursion"))
    checks = [("1,000.50" in a.final and "700" not in a.final, a.meta["freshness"]["status"] == "fresh", "finance.example" in a.final,
               "could not fetch" in b.final and "700" not in b.final, c.final == "recursion calls itself" and "freshness" not in (c.meta or {}))]
    return _pct(sum(checks[0]), len(checks[0]))


SCENARIOS = {"recall": _recall, "paraphrase": _paraphrase, "entity_link": _entity_link, "contradiction": _contradiction, "ranking": _ranking, "plan_quality": _plan_quality,
             "freshness": _freshness}


def run_scenarios() -> dict:
    out = {}
    for name, fn in SCENARIOS.items():
        try:
            out[name] = fn()
        except Exception:  # noqa: BLE001 - a crashing scenario is a zero, not a crashed eval run
            out[name] = 0.0
    return out


class BrainEval:
    def __init__(self, store, cards: CardStore | None = None):
        self.st, self.cards = store, cards
        store.conn.executescript(SCHEMA)

    @dbcall
    def history(self, limit=20) -> list[dict]:
        return [{"id": r["id"], "day": r["day"], **json.loads(r["scores"])} for r in
                self.st.conn.execute("select * from brain_eval order by id desc limit ?", (limit,))]

    def run(self, day=None) -> dict:
        day = str(day or datetime.date.today())
        prev = self.history(1)
        scores = run_scenarios()
        scores["total"] = round(sum(scores.values()) / len(scores), 1)
        with self.st.conn:
            self.st.conn.execute("insert into brain_eval(ts, day, scores) values(?,?,?)",
                                 (datetime.datetime.now(datetime.UTC).isoformat(), day, json.dumps(scores)))
        regressions = [{"scenario": k, "before": prev[0][k], "after": v} for k, v in scores.items()
                       if prev and k in prev[0] and prev[0][k] - v > TOLERANCE]
        if regressions and self.cards is not None:
            body = "\n".join(f"{r['scenario']}: {r['before']:.0f} -> {r['after']:.0f}" for r in regressions)
            self.cards.upsert(uid=f"brain-eval:{day}", day=day, kind="info", category="brain-eval",
                              title="The assistant's memory checks got worse", body=body + "\nSomething changed that affects how well it remembers or plans.")
        return {"day": day, "scores": scores, "total": scores["total"], "regressions": regressions}


def main(argv=None) -> int:
    scores = run_scenarios()
    scores["total"] = round(sum(scores.values()) / len(scores), 1)
    for k, v in scores.items():
        print(f"{k:14s} {v:5.1f}")
    return 0 if all(v >= 100.0 for k, v in scores.items() if k != "total") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
