import sqlite3

import pytest

from kai.store import Store


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "k.db")


def test_create_and_list_sessions_newest_activity_first(st):
    a = st.create_session()
    b = st.create_session("Second")
    st.add_chat(a, "user", "text", "ping")  # activity on a moves it to the top
    assert [s["id"] for s in st.list_sessions()] == [a, b]
    assert st.get_session(b)["title"] == "Second"


def test_rename_and_archive(st):
    a = st.create_session()
    st.rename_session(a, "  My chat  ")
    assert st.get_session(a)["title"] == "My chat"
    st.archive_session(a)
    assert st.list_sessions() == []
    assert st.get_session(a)["archived"] == 1


def test_rename_rejects_blank(st):
    a = st.create_session("Keep")
    st.rename_session(a, "   ")
    assert st.get_session(a)["title"] == "Keep"


def test_auto_title_from_first_user_message_only_once(st):
    a = st.create_session()
    st.add_chat(a, "user", "text", "Build me a very long-winded todo application please " * 3)
    t1 = st.get_session(a)["title"]
    assert t1 != "New chat" and len(t1) <= 50
    st.add_chat(a, "user", "text", "second message")
    assert st.get_session(a)["title"] == t1


def test_custom_title_not_overwritten(st):
    a = st.create_session("Named")
    st.add_chat(a, "user", "text", "hello")
    assert st.get_session(a)["title"] == "Named"


def test_task_sessions_hidden_from_list_and_reused(st):
    tid = st.create_task("web", "me", "x")
    s1 = st.task_session(tid)
    assert s1 == st.task_session(tid) == f"task-{tid}"
    assert st.get_session(s1)["task_id"] == tid
    assert s1 not in [s["id"] for s in st.list_sessions()]


def test_client_id_dedupes_user_messages(st):
    a = st.create_session()
    m1 = st.add_chat(a, "user", "text", "hi", client_id="c1")
    m2 = st.add_chat(a, "user", "text", "hi", client_id="c1")
    assert m1 == m2
    assert len(st.get_chat(a)) == 1
    assert st.get_chat_by_client(a, "c1")["id"] == m1


def test_same_client_id_allowed_in_different_sessions(st):
    a, b = st.create_session(), st.create_session()
    assert st.add_chat(a, "user", "text", "x", client_id="c") != st.add_chat(b, "user", "text", "x", client_id="c")


def test_get_chat_after_id(st):
    a = st.create_session()
    ids = [st.add_chat(a, "user", "text", str(i)) for i in range(3)]
    assert [m["content"] for m in st.get_chat(a, after_id=ids[0])] == ["1", "2"]


def test_legacy_session_string_autocreated(st):
    st.add_chat("default", "user", "text", "old style")
    assert st.get_session("default") is not None


def test_migrates_old_chat_table_without_client_id(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript("create table chat_message(id integer primary key autoincrement, session text not null, "
                    "role text not null, kind text not null, content text not null, task_id integer, ts text not null);"
                    "insert into chat_message(session,role,kind,content,ts) values('default','user','text','legacy','t');")
    c.commit(); c.close()
    st = Store(p)
    assert st.get_chat("default")[0]["content"] == "legacy"
    st.add_chat("default", "user", "text", "new", client_id="z")
    assert st.get_chat_by_client("default", "z")["content"] == "new"
