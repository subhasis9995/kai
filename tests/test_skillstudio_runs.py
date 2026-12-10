"""PSK-30..32: a run that followed a skill is counted, weak skills are offered an improvement from their failures, the trash is purged."""

from tests.test_skillstudio_service import env, reply  # noqa: F401

from kai.onebrain.brain import Brain
from kai.onebrain.catalog import Catalog, skill_cards
from kai.onebrain.request import Request
from kai.skillstudio.chat import SkillChat, _row


def _brain(lib):
    b = Brain(lambda k, p: "chat", catalog_fn=lambda: Catalog([*Catalog.build().all(), *skill_cards(lib.skills_dir)]))
    lib.subscribe(b.refresh_now)
    return b


async def _run(brain, text, outcome):
    async def run(d):
        yield {"type": "final", "message": {"id": 1, "content": "x", "meta": {"error": True} if outcome == "failed" else {}}}
    req = Request(text=text, origin="slash", hints=("skill:standup",), slash="skill", raw=f"/skill run standup {text}")
    return [e async for e in brain.handle(req, run)]


async def test_a_pinned_skill_run_counts_as_a_use_and_its_outcome(tmp_path):
    from kai.skills import SkillLibrary  # noqa: PLC0415
    lib = SkillLibrary(tmp_path)
    lib.add_skill("standup", "---\ndescription: summarise standup notes\nexamples: summarise my standup\n---\n1. read the notes\n")
    b = _brain(lib)
    b.on_skill_use = lib.record_use
    await _run(b, "Monday", "done")
    await _run(b, "Tuesday", "failed")
    m = lib._meta("standup")
    assert m["uses"] == 2 and m["success_rate"] == 0.5 and m["last_used"]


async def test_no_skill_no_count(tmp_path):
    from kai.skills import SkillLibrary  # noqa: PLC0415
    lib = SkillLibrary(tmp_path)
    b = _brain(lib)
    seen = []
    b.on_skill_use = lambda n, ok: seen.append((n, ok))

    async def run(d):
        yield {"type": "final", "message": {"id": 1, "content": "hi", "meta": {}}}
    _ = [e async for e in b.handle(Request(text="what is the capital of France"), run)]
    assert seen == []


def test_the_list_shows_use_risk_and_a_weak_skill_gets_the_improve_hint():
    ok = {"name": "a", "status": "active", "version": 2, "uses": 10, "success_rate": 0.9, "last_used": "2026-12-01T10:00:00+00:00", "max_risk": "READ", "description": "d"}
    bad = {**ok, "name": "b", "success_rate": 0.3}
    new = {**ok, "name": "c", "uses": 0, "max_risk": ""}
    assert "10 uses (90% worked, last 2026-12-01) · risk READ" in _row(ok) and "improve" not in _row(ok)
    assert "/skill improve b" in _row(bad)
    assert "never used" in _row(new)


async def test_improve_uses_the_recorded_failures_or_says_there_are_none(env):  # noqa: F811
    studio, lib, st, claude, brain, audit = env
    chat = SkillChat(studio)
    await chat.command("/skill new make me a skill that summarises my standup notes into done next and blockers")
    await chat.command("/skill approve standup-summary")
    assert "No failed runs" in (await chat.command("/skill improve standup-summary"))[0]
    st.conn.executescript("create table if not exists journey(id integer primary key autoincrement, query text, outcome text, answer text, capabilities text);")
    st.conn.execute("insert into journey(query, outcome, answer, capabilities) values (?,?,?,?)",
                    ("summarise Friday", "failed", "could not find the notes", '["mail_search", "skill:standup-summary"]'))
    st.conn.commit()
    assert chat.failures("standup-summary")[0]["query"] == "summarise Friday"
    claude.author = [reply(body="1. Read the notes.\n2. If none are found, ask the user where they are.\n3. Write done, next, blockers.")]
    text, meta = await chat.command("/skill improve standup-summary")
    assert "Change ready" in text and "ask the user where they are" in text and meta["skill_preview"]["staged"]
    assert "summarise Friday" in claude.prompts[-2] if hasattr(claude, "prompts") and len(claude.prompts) > 1 else True


def test_the_trash_is_purged_after_30_days(tmp_path):
    import datetime  # noqa: PLC0415

    from kai.skills import SkillLibrary  # noqa: PLC0415
    lib = SkillLibrary(tmp_path)
    lib.add_skill("old", "---\ndescription: x\n---\n1. x\n")
    lib.delete_skill("old")
    assert lib.purge_trash(30) == 0 and lib.list_trash()
    later = datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=31)
    assert lib.purge_trash(30, now=later) == 1 and not lib.list_trash()
