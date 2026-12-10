from kai.errors import Result
from kai.ladder import Ladder
from kai.memory import MemoryStore
from kai.profile import ProfileStore
from kai.store import Store
from test_ladder import EV, A, FakeLLM, Q, W


async def _ev(qs):
    return Result.success(EV)


def mk(tmp_path, script, style=None):
    st = Store(tmp_path / "d.db")
    ms = MemoryStore(st)
    ms.add("User is planning a trip to Darjeeling in October", "goal")
    lad = Ladder(FakeLLM(script), ProfileStore(st), _ev, memory=ms, style=style)
    return lad, ms


async def test_local_prompts_get_memory_but_claude_does_not_by_default(tmp_path):
    lad, ms = mk(tmp_path, {"assess": [A("d", 0.9, expert=True)], "query_writer": [Q], "web_answer": [W("w", 0.9)],
                            "expert": ["Plan here"]})
    [_ async for _ in lad.run("plan my Darjeeling trip")]
    assert "Darjeeling in October" in lad.llm.prompts["assess"][0]
    assert "Darjeeling in October" in lad.llm.prompts["web_answer"][0]
    assert "Darjeeling in October" not in lad.llm.prompts["expert"][0]  # never leaves the PC unless enabled


async def test_share_toggle_lets_claude_see_memory(tmp_path):
    lad, ms = mk(tmp_path, {"assess": [A("d", 0.9, expert=True)], "query_writer": [Q], "web_answer": [W("w", 0.9)],
                            "expert": ["Plan here"]})
    ms.set_share_with_claude(True)
    [_ async for _ in lad.run("plan my Darjeeling trip")]
    assert "Darjeeling in October" in lad.llm.prompts["expert"][0]


async def test_style_paragraph_local_always_claude_only_if_shared(tmp_path):
    lad, ms = mk(tmp_path, {"assess": [A("d", 0.9, expert=True)], "query_writer": [Q], "web_answer": [W("w", 0.9)],
                            "expert": ["x"]}, style=lambda for_claude: "" if for_claude else "Style: short, direct answers.")
    [_ async for _ in lad.run("plan my trip")]
    assert "Style: short" in lad.llm.prompts["assess"][0] and "Style: short" not in lad.llm.prompts["expert"][0]


async def test_memory_failure_does_not_block_answer(tmp_path):
    lad, ms = mk(tmp_path, {"assess": [A("ok", 0.95)]})

    class Boom:
        def context(self, *a, **k):
            raise RuntimeError("db locked")

    lad.memory = Boom()
    ev = [e async for e in lad.run("what is photosynthesis")]
    assert ev[-1]["answer"].tier == "local"
