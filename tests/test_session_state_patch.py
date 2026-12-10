"""PCH-04: chat working memory is merged per key, so a slow summary write can no longer erase a pending question or run ref."""
import threading

from kai.store import Store


def test_patch_merges_and_pops(tmp_path):
    st = Store(tmp_path / "d.db")
    sid = st.create_session("New chat")
    st.patch_session_state(sid, {"pending": {"kind": "x"}})
    st.patch_session_state(sid, {"summary": {"upto": 3, "text": "s"}})
    assert st.get_session_state(sid) == {"pending": {"kind": "x"}, "summary": {"upto": 3, "text": "s"}}
    out = st.patch_session_state(sid, pop=["pending"])
    assert out == {"summary": {"upto": 3, "text": "s"}} == st.get_session_state(sid)


def test_patch_with_fn_is_atomic(tmp_path):
    st = Store(tmp_path / "d.db")
    sid = st.create_session("New chat")

    def bump(s):
        s["n"] = s.get("n", 0) + 1

    threads = [threading.Thread(target=lambda: [st.patch_session_state(sid, fn=bump) for _ in range(50)]) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert st.get_session_state(sid)["n"] == 200


def test_concurrent_writers_keep_both_keys(tmp_path):
    st = Store(tmp_path / "d.db")
    sid = st.create_session("New chat")
    a = threading.Thread(target=lambda: [st.patch_session_state(sid, {"a": i}) for i in range(100)])
    b = threading.Thread(target=lambda: [st.patch_session_state(sid, {"b": i}) for i in range(100)])
    a.start(), b.start(), a.join(), b.join()
    assert st.get_session_state(sid) == {"a": 99, "b": 99}
