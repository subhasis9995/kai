"""PCH-05: chat history is budgeted and has no blind spot between the rolling summary and the window."""
from kai.chat import HISTORY, ChatEngine
from kai.chat_context import HISTORY_CHARS, clip, fit_lines
from kai.store import Store


def test_clip_keeps_head_and_tail():
    t = "A" * 1000 + "Z" * 1000
    out = clip(t, 200)
    assert out.startswith("A") and out.endswith("Z") and len(out) < 260 and "cut" in out
    assert clip("short", 200) == "short"


def test_fit_lines_keeps_summary_and_newest():
    lines = ["Earlier in this chat (summary): s"] + [f"user: m{i} " + "x" * 900 for i in range(20)]
    out = fit_lines(lines, 3000)
    assert out.startswith("Earlier in this chat") and "m19" in out and "m0 " not in out
    assert len(out) <= 3000


async def test_messages_between_summary_and_window_are_not_lost(tmp_path):
    st = Store(tmp_path / "d.db")
    chat = ChatEngine(st, llm=None, search=None)
    sid = st.create_session("New chat")
    ids = [st.add_chat(sid, "user" if i % 2 == 0 else "assistant", "text", f"message number {i}") for i in range(HISTORY + 3)]
    st.patch_session_state(sid, {"summary": {"upto": ids[0], "text": "the user asked about Kafka"}})
    hist = await chat._history(sid)
    assert "the user asked about Kafka" in hist
    for i in (1, 2):   # fell out of the window after the summary was written: still present, verbatim
        assert f"message number {i}" in hist
    assert f"message number {HISTORY + 2}" in hist


async def test_a_huge_pasted_report_does_not_blow_the_history(tmp_path):
    st = Store(tmp_path / "d.db")
    chat = ChatEngine(st, llm=None, search=None)
    sid = st.create_session("New chat")
    st.add_chat(sid, "assistant", "text", "REPORT START " + "y" * 50_000 + " REPORT END")
    st.add_chat(sid, "user", "text", "what about its debt?")
    hist = await chat._history(sid)
    assert len(hist) <= HISTORY_CHARS and "REPORT START" in hist and "REPORT END" in hist and "its debt" in hist
