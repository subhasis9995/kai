"""PCH-06: chat titles follow the conversation (model title after turn 1, re-checked every few turns), never override a user rename."""
from kai.chat import ChatEngine
from kai.store import Store


class Bus:
    def __init__(self):
        self.events = []

    def publish(self, name, data):
        self.events.append((name, data))


def engine(tmp_path, title_reply):
    st = Store(tmp_path / "d.db")
    calls = []

    async def llm(kind, prompt):
        calls.append(prompt)
        return title_reply(prompt) if callable(title_reply) else title_reply
    chat = ChatEngine(st, llm=llm, search=None)
    chat.event_bus = Bus()
    return st, chat, calls


def test_heuristic_title_strips_the_slash_word(tmp_path):
    st = Store(tmp_path / "d.db")
    sid = st.create_session()
    st.add_chat(sid, "user", "text", "/research quantum batteries in India")
    assert st.get_session(sid)["title"] == "quantum batteries in India"


def test_main_conversation_default_is_titled_too(tmp_path):
    st = Store(tmp_path / "d.db")
    sid = st.create_session("Main conversation")
    st.add_chat(sid, "user", "text", "plan my trip to Puri")
    assert st.get_session(sid)["title"] == "plan my trip to Puri"


async def test_model_title_after_first_turn_and_event(tmp_path):
    st, chat, _ = engine(tmp_path, '"Trip Planning: Puri"\n')
    sid = st.create_session()
    st.add_chat(sid, "user", "text", "hey can you help me plan my trip to puri next month")
    st.add_chat(sid, "assistant", "text", "Sure...")
    await chat._retitle(sid)
    assert st.get_session(sid)["title"] == "Trip Planning: Puri"
    assert ("chat_session_updated", {"session_id": sid, "title": "Trip Planning: Puri"}) in chat.event_bus.events


async def test_retitles_when_the_topic_moves_on(tmp_path):
    st, chat, calls = engine(tmp_path, "GPU upgrade options")
    sid = st.create_session()
    for i in range(6):
        st.add_chat(sid, "user", "text", f"question {i} about my graphics card")
        st.add_chat(sid, "assistant", "text", "answer")
    st.set_auto_title(sid, "Trip to Puri")
    await chat._retitle(sid)
    assert st.get_session(sid)["title"] == "GPU upgrade options" and "Trip to Puri" in calls[-1]


async def test_not_every_turn(tmp_path):
    st, chat, calls = engine(tmp_path, "X")
    sid = st.create_session()
    for i in range(3):
        st.add_chat(sid, "user", "text", f"q{i}")
    await chat._retitle(sid)
    assert calls == []


async def test_user_rename_is_never_overridden(tmp_path):
    st, chat, calls = engine(tmp_path, "Model Title")
    sid = st.create_session()
    st.add_chat(sid, "user", "text", "hello there")
    st.rename_session(sid, "My own name")
    await chat._retitle(sid)
    assert st.get_session(sid)["title"] == "My own name" and calls == []
    assert st.set_auto_title(sid, "Other") is False


async def test_bad_model_output_keeps_the_title(tmp_path):
    st, chat, _ = engine(tmp_path, "")
    sid = st.create_session()
    st.add_chat(sid, "user", "text", "hello there friend")
    await chat._retitle(sid)
    assert st.get_session(sid)["title"] == "hello there friend"


async def test_new_title_is_remembered_as_an_episode(tmp_path):
    st, chat, _ = engine(tmp_path, "Trip Planning: Puri")
    seen = []
    chat.cortex = type("Cx", (), {"remember_episodic": lambda self, src, text, ctx: seen.append((src, text))})()
    sid = st.create_session()
    st.add_chat(sid, "user", "text", "help me plan a trip to puri next month")
    await chat._retitle(sid)
    assert seen == [(f"chat:{sid}", "Chat topic: Trip Planning: Puri")]
