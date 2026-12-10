"""Tests for H-C1 / HF-1: async recall entry points and ensuring recall/context does not block event loop."""
import threading

from kai.brain import Brain
from kai.cognition import Cognition
from kai.memory import MemoryStore
from kai.memory_cortex import MemoryCortex
from kai.onebrain.context import ContextBuilder
from kai.store import Store


class FakeEmbedder:
    def __init__(self):
        self.sync_calls = []
        self.aembed_calls = []

    def __call__(self, text):
        self.sync_calls.append((text, threading.get_ident()))
        return "fake:3", [1.0, 0.0, 0.0]

    async def aembed(self, text):
        self.aembed_calls.append((text, threading.get_ident()))
        return "fake:3", [1.0, 0.0, 0.0]


async def test_brain_acontext_uses_aembed_and_runs_row_work_off_loop(tmp_path):
    st = Store(tmp_path / "m.db")
    embed = FakeEmbedder()
    ms = MemoryStore(st, embed=embed)
    cx = MemoryCortex(st)
    brain = Brain(ms, cx, embed=embed)

    ms.add("User's dog is Bruno")
    embed.sync_calls.clear()

    loop_thread = threading.get_ident()
    got = await brain.acontext("my dog")
    assert "Bruno" in got
    assert len(embed.aembed_calls) == 1
    assert embed.aembed_calls[0][0] == "my dog"
    assert embed.aembed_calls[0][1] == loop_thread
    # Any sync embed calls (e.g. row work inside recall) must NOT have run on the event loop thread
    assert all(tid != loop_thread for _, tid in embed.sync_calls)


async def test_cognition_uses_acontext():
    loop_thread = threading.get_ident()

    class FakeBrain:
        def __init__(self):
            self.acontext_called = False

        async def acontext(self, goal, k=5, for_claude=False, hops=1):
            assert threading.get_ident() == loop_thread
            self.acontext_called = True
            return "What you know about the user:\n- dog is Bruno"

        def context(self, goal, k=5, for_claude=False, hops=1):
            raise AssertionError("sync context must not be called when acontext exists")

    fake_brain = FakeBrain()
    cog = Cognition(None, None, None, brain=fake_brain)
    ctx = await cog._assemble_context("pet question")
    assert fake_brain.acontext_called is True
    assert "dog is Bruno" in ctx


async def test_context_builder_runs_sync_memory_off_loop():
    loop_thread = threading.get_ident()

    class SyncOnlyMemory:
        def __init__(self):
            self.thread_ids = []

        def context(self, goal, k=5, for_claude=False):
            self.thread_ids.append(threading.get_ident())
            return "User fact from sync memory"

    mem = SyncOnlyMemory()
    builder = ContextBuilder(memory=mem)
    pack = await builder.build("my goal")
    assert "User fact from sync memory" in pack.sections.get("memory", "")
    assert len(mem.thread_ids) == 1
    assert mem.thread_ids[0] != loop_thread
