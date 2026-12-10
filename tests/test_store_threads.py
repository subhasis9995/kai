import threading

from kai.store import Store


def test_concurrent_reads_and_writes_never_corrupt_or_crash(tmp_path):
    st = Store(tmp_path / "d.db")
    errors = []

    def writer(n):
        try:
            for i in range(150):
                st.set_setting(f"k{n}", i)
                st.add_chat("s", "user", "text", f"m{n}-{i}")
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    def reader():
        try:
            for _ in range(300):
                st.get_setting("k0")
                st.conn.execute("select count(*) from chat_message").fetchone()[0]
                list(st.conn.execute("select id from chat_message limit 5"))
        except Exception as e:  # noqa: BLE001
            errors.append(repr(e))

    ts = [threading.Thread(target=writer, args=(i,)) for i in range(4)] + [threading.Thread(target=reader) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert errors == [] and st.conn.execute("select count(*) from chat_message").fetchone()[0] == 600


def test_transaction_context_rolls_back_on_error(tmp_path):
    st = Store(tmp_path / "d.db")
    try:
        with st.conn:
            st.conn.execute("insert into setting(key,value) values('a','1')")
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    assert st.get_setting("a") is None
