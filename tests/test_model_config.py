import asyncio

import pytest

from kai.config import Config
from kai.errors import ProviderDown
from kai.llm import RoleLLM
from kai.model_config import KIND_TO_ROLE, ROLES, ModelConfig
from kai.providers import ProviderError
from kai.store import Store

CFG = Config(local_model="qwen3:4b-instruct", embed_model="nomic-embed-text")


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


class FakeProvider:
    def __init__(self, pid="ollama", replies=None, fail=0):
        self.id, self.replies, self.fail, self.calls = pid, list(replies or ["ok"]), fail, []

    async def chat(self, model, messages, options=None):
        self.calls.append(("chat", model, messages, options))
        if self.fail:
            self.fail -= 1
            raise ProviderError("down")
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

    async def stream(self, model, messages, options=None):
        self.calls.append(("stream", model, messages, options))
        for x in ["a", "b"]:
            yield x


def mc(st, providers=None):
    providers = providers or {"ollama": FakeProvider()}
    return ModelConfig(st, CFG, provider_factory=lambda pid: providers[pid])


def test_settings_table_roundtrip(st):
    assert st.get_setting("x") is None and st.get_setting("x", "d") == "d"
    st.set_setting("x", {"a": 1})
    assert st.get_setting("x") == {"a": 1}
    st.set_setting("x", [1, 2])
    assert st.get_setting("x") == [1, 2]
    st.delete_setting("x")
    assert st.get_setting("x") is None


def test_default_roles_come_from_config(st):
    r = mc(st).roles()
    assert set(r) == set(ROLES)
    assert r["router"] == {"provider": "ollama", "model": "qwen3:4b-instruct"}
    assert r["embeddings"] == {"provider": "ollama", "model": "nomic-embed-text"}


def test_set_role_persists_across_instances(st):
    mc(st).set_role("chat", "ollama", "gemma4:12b")
    assert mc(st).roles()["chat"]["model"] == "gemma4:12b"
    assert mc(st).roles()["router"]["model"] == "qwen3:4b-instruct"  # others untouched


@pytest.mark.parametrize("role,prov,model", [("nope", "ollama", "m"), ("chat", "ghost", "m"), ("chat", "ollama", "  ")])
def test_set_role_validation(st, role, prov, model):
    with pytest.raises(ValueError):
        ModelConfig(st, CFG).set_role(role, prov, model)


def test_kind_to_role_mapping_is_complete():
    """C-B1: `chat_step` (chat tool-calling) and `agent_step` (browser tool-calling, renamed off the
    shared `step` kind it used to collide with orchestrator's plain-text soft-step) both route to the
    dedicated `agent_step` role now, instead of `chat`/`soft_step` - choosing a tool to call is a
    different competence from writing prose, and deserves its own tunable model in Settings."""
    assert KIND_TO_ROLE == {"route": "router", "chat": "chat", "answer": "search", "task_qa": "task_qa",
                            "step": "soft_step", "summary": "summary", "chat_step": "agent_step",
                            "agent_step": "agent_step", "assess": "chat", "query_writer": "router",
                            "web_answer": "search", "contextualize": "router", "understand": "router",
                            "title": "router"}   # PCH-06
    assert set(KIND_TO_ROLE.values()) <= set(ROLES)


def test_agent_step_and_vision_roles_exist():
    """C-B1: `agent_step` (tool-calling) and `vision` (screenshots/images, routed to the H2 tier once
    PC-24 lands) are configurable roles like any other."""
    assert "agent_step" in ROLES and "vision" in ROLES


def test_endpoints_add_list_without_leaking_key_and_remove(st):
    c = ModelConfig(st, CFG)
    c.add_endpoint("my-server", "http://127.0.0.1:8080/v1", api_key="sekret")
    ep = c.endpoints()
    assert ep == [{"name": "my-server", "base_url": "http://127.0.0.1:8080/v1", "has_key": True}]
    assert "sekret" not in repr(ep)
    c.add_endpoint("my-server", "http://127.0.0.1:9090/v1")  # same name = update
    assert len(c.endpoints()) == 1 and c.endpoints()[0]["base_url"].endswith("9090/v1")
    c.remove_endpoint("my-server")
    assert c.endpoints() == []


@pytest.mark.parametrize("name", ["", "ollama", "Bad Name", "a/b"])
def test_endpoint_name_validation(st, name):
    with pytest.raises(ValueError):
        ModelConfig(st, CFG).add_endpoint(name, "http://x/v1")


def test_endpoint_url_must_be_http(st):
    with pytest.raises(ValueError):
        ModelConfig(st, CFG).add_endpoint("ok", "file:///etc/passwd")


def test_role_can_use_endpoint_and_removal_resets_it(st):
    c = ModelConfig(st, CFG)
    c.add_endpoint("srv", "http://h/v1")
    c.set_role("chat", "srv", "llama")
    assert c.roles()["chat"] == {"provider": "srv", "model": "llama"}
    c.remove_endpoint("srv")
    assert c.roles()["chat"] == {"provider": "ollama", "model": "qwen3:4b-instruct"}


def test_resolve_kind(st):
    prov = {"ollama": FakeProvider()}
    c = mc(st, prov)
    c.set_role("summary", "ollama", "tiny")
    p, model = c.resolve("summary")
    assert p is prov["ollama"] and model == "tiny"
    assert c.resolve("route")[1] == "qwen3:4b-instruct"
    assert c.resolve("unknown-kind")[1] == "qwen3:4b-instruct"  # falls back to chat role


# ------------------------------------------------------------------ RoleLLM
async def test_rolellm_uses_role_model_at_call_time(st):
    p = FakeProvider(replies=["one"])
    c = mc(st, {"ollama": p})
    llm = RoleLLM(c)
    assert await llm("chat", "hi") == "one"
    assert p.calls[-1][1] == "qwen3:4b-instruct"
    c.set_role("chat", "ollama", "gemma4:12b")  # change while the app is running
    await llm("chat", "hi")
    assert p.calls[-1][1] == "gemma4:12b"
    await llm("route", "hi")
    assert p.calls[-1][1] == "qwen3:4b-instruct"  # router role untouched


async def test_rolellm_builds_system_and_user_messages_and_options(st):
    p = FakeProvider()
    await RoleLLM(mc(st, {"ollama": p}))("route", "classify me")
    msgs, opts = p.calls[-1][2], p.calls[-1][3]
    assert msgs[0]["role"] == "system" and "intent" in msgs[0]["content"]
    assert msgs[1] == {"role": "user", "content": "classify me"}
    assert opts["num_ctx"] >= 8192


@pytest.mark.parametrize("kind", ["agent_step", "chat_step"])
async def test_rolellm_samples_cold_when_the_model_must_pick_one_tool_action(st, kind):
    """Choosing the next tool call as JSON is where a 4B model's default randomness hurts (it re-snapshotted a page it had just read)."""
    p = FakeProvider()
    await RoleLLM(mc(st, {"ollama": p}))(kind, "pick an action")
    assert p.calls[-1][3]["temperature"] <= 0.2


@pytest.mark.parametrize("kind", ["chat", "summary", "route"])
async def test_rolellm_leaves_the_sampling_of_other_calls_alone(st, kind):
    p = FakeProvider()
    await RoleLLM(mc(st, {"ollama": p}))(kind, "hello")
    assert "temperature" not in p.calls[-1][3]


async def test_the_shared_options_dict_is_never_mutated(st):
    from kai import llm
    before = dict(llm.OPTIONS)
    p = FakeProvider()
    await RoleLLM(mc(st, {"ollama": p}))("agent_step", "x")
    assert llm.OPTIONS == before and "temperature" not in llm.OPTIONS


@pytest.mark.parametrize("kind", ["agent_step", "chat_step"])
async def test_an_action_call_gets_a_short_system_line_not_the_raw_unfilled_template(st, kind):
    """The user prompt already carries the filled instructions. Sending the raw template (literal {goal}, {tools}) as the system message too made a 4B
    model re-snapshot a page it had just read: 4 of 4 live probes looped with it and 4 of 4 answered without it."""
    p = FakeProvider()
    await RoleLLM(mc(st, {"ollama": p}))(kind, "THE FULL FILLED PROMPT")
    system, user = p.calls[-1][2]
    assert system["role"] == "system" and "{goal}" not in system["content"] and "{tools}" not in system["content"]
    assert len(system["content"]) < 200 and "JSON" in system["content"]
    assert user == {"role": "user", "content": "THE FULL FILLED PROMPT"}


async def test_other_kinds_keep_their_own_system_prompt(st):
    p = FakeProvider()
    await RoleLLM(mc(st, {"ollama": p}))("route", "x")
    assert "intent" in p.calls[-1][2][0]["content"]


async def test_rolellm_retries_once_then_succeeds(st):
    p = FakeProvider(replies=["fine"], fail=1)
    assert await RoleLLM(mc(st, {"ollama": p}))("chat", "x") == "fine"
    assert len(p.calls) == 2


async def test_rolellm_retries_empty_reply(st):
    p = FakeProvider(replies=["", "real"])
    assert await RoleLLM(mc(st, {"ollama": p}))("chat", "x") == "real"


async def test_rolellm_raises_after_two_failures(st):
    p = FakeProvider(fail=5)
    with pytest.raises(ProviderDown, match="down"):
        await RoleLLM(mc(st, {"ollama": p}))("chat", "x")


async def test_rolellm_strips_reasoning(st):
    p = FakeProvider(replies=["<think>hmm</think>answer"])
    assert await RoleLLM(mc(st, {"ollama": p}))("chat", "x") == "answer"


async def test_rolellm_stream(st):
    p = FakeProvider()
    assert [x async for x in RoleLLM(mc(st, {"ollama": p})).stream("chat", "x")] == ["a", "b"]
    assert p.calls[-1][0] == "stream"


async def test_ladder_kinds_resolve_to_roles_and_prompts(tmp_path):
    from kai.config import Config
    from kai.llm import RoleLLM
    from kai.model_config import KIND_TO_ROLE, ModelConfig
    from kai.store import Store
    assert KIND_TO_ROLE["assess"] == "chat" and KIND_TO_ROLE["web_answer"] == "search"
    sent = []

    class P:
        async def chat(self, model, messages, options):
            sent.append(messages)
            return "ok"

    mc = ModelConfig(Store(tmp_path / "d.db"), Config(), provider_factory=lambda pid: P())
    assert await RoleLLM(mc)("assess", "hi") == "ok"
    assert "answering brain" in sent[0][0]["content"]


async def test_rolellm_calls_resources_before_use_and_awaits_it(st):
    seen = []

    class Res:
        async def before_use(self, pid, model):
            seen.append((pid, model))
    p = FakeProvider(replies=["ok"])
    assert await RoleLLM(mc(st, {"ollama": p}), Res())("chat", "x") == "ok"
    assert seen == [("ollama", "qwen3:4b-instruct")]


async def test_rolellm_timeout_error_is_preserved_typed(st):
    from kai.errors import Timeout
    from kai.providers import ProviderTimeout

    class Slow(FakeProvider):
        async def chat(self, model, messages, options=None):
            raise ProviderTimeout("slow")
    with pytest.raises(Timeout):
        await RoleLLM(mc(st, {"ollama": Slow()}))("chat", "x")


async def test_rolellm_cancellation_propagates(st):
    started = asyncio.Event()

    class Hang(FakeProvider):
        async def chat(self, model, messages, options=None):
            started.set()
            await asyncio.sleep(30)
    t = asyncio.create_task(RoleLLM(mc(st, {"ollama": Hang()}))("chat", "x"))
    await asyncio.wait_for(started.wait(), 2)
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t


async def test_rolellm_stream_closes_provider_stream_when_closed_early(st):
    closed = []

    class P(FakeProvider):
        async def stream(self, model, messages, options=None):
            try:
                yield "a"
                yield "b"
            finally:
                closed.append(True)
    it = RoleLLM(mc(st, {"ollama": P()})).stream("chat", "x").__aiter__()
    assert await it.__anext__() == "a"
    await it.aclose()
    assert closed == [True]


async def test_roles_changed_callback_runs_in_the_background_from_async_code(st):
    done = asyncio.Event()
    c = mc(st)

    async def cb():
        done.set()
    c.on_roles_changed = cb
    c.set_role("chat", "ollama", "other")
    await asyncio.wait_for(done.wait(), 2)


async def test_roles_changed_failure_is_contained(st):
    c = mc(st)
    ran = asyncio.Event()

    async def cb():
        ran.set()
        raise RuntimeError("engine down")
    c.on_roles_changed = cb
    c.set_role("chat", "ollama", "other")          # must not raise
    await asyncio.wait_for(ran.wait(), 2)
    await c._sup.cancel_all()


def test_roles_changed_from_a_sync_thread_without_app_loop_runs_to_completion(st):
    seen = []
    c = mc(st)
    c.on_roles_changed = lambda: seen.append(1)
    c.set_role("chat", "ollama", "other")
    assert seen == [1]


def test_a_kind_without_a_prompt_file_gets_a_neutral_system_line_not_a_key_error():
    """Live: `entity_extract` has no prompts/*.md, so every call raised KeyError inside RoleLLM; the gateway counted those as
    provider failures and opened the local circuit, and the next chats fell over to Claude."""
    from kai.claude_llm import ClaudeLLM
    from kai.llm import RoleLLM
    msgs = RoleLLM._messages("no_such_kind_xyz", "List the entities.")
    assert msgs[0]["role"] == "system" and msgs[0]["content"] and msgs[1]["content"] == "List the entities."
    assert ClaudeLLM._system(ClaudeLLM.__new__(ClaudeLLM), "no_such_kind_xyz")


def test_default_local_applies_to_all_roles_but_embeddings(st):
    m = mc(st)
    m.set_role("chat", "ollama", "gemma4:12b")
    m.set_default_local("ollama", "gemma4:12b")
    r = m.roles()
    assert r["router"] == {"provider": "ollama", "model": "gemma4:12b"}
    assert r["chat"] == {"provider": "ollama", "model": "gemma4:12b"}          # old per-role override cleared
    assert r["embeddings"] == {"provider": "ollama", "model": "nomic-embed-text"}
    assert mc(st).roles()["agent_step"]["model"] == "gemma4:12b"              # persists across instances


def test_default_local_keeps_vision_role_override(st):
    m = mc(st)
    m.set_role("vision", "ollama", "llava:7b")
    m.set_default_local("ollama", "gemma4:12b")
    assert m.roles()["vision"]["model"] == "llava:7b"


def test_default_local_rejects_blank_and_unknown_provider(st):
    m = mc(st)
    with pytest.raises(ValueError):
        m.set_default_local("ollama", " ")
    with pytest.raises(ValueError):
        m.set_default_local("nope", "x")
