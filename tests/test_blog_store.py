"""PBW-02 / BW-2: Blog store persistence, schema, roundtrip, and legal status transitions."""

import pytest

from kai.blog.store import BlogStore
from kai.errors import NotFound, Validation
from kai.store import Store


def make(tmp_path):
    st = Store(tmp_path / "b.db")
    return BlogStore(st), st


def test_create_and_roundtrip_post(tmp_path):
    bs, _ = make(tmp_path)
    bid = bs.create_post(
        topic="Kafka rebalancing protocols",
        slug="kafka-rebalancing-protocols",
        blog_type="deep_dive",
        stack="Java, Apache Kafka",
        audience="engineers",
        session="s1",
    )
    post = bs.get_post(bid)
    assert post["status"] == "scoping"
    assert post["topic"] == "Kafka rebalancing protocols"
    assert post["slug"] == "kafka-rebalancing-protocols"
    assert post["blog_type"] == "deep_dive"
    assert post["stack"] == "Java, Apache Kafka"
    assert post["audience"] == "engineers"
    assert post["session"] == "s1"
    assert post["visual_prompts"] == {}
    assert post["code_snippets"] == []


def test_status_transitions_and_updates(tmp_path):
    bs, _ = make(tmp_path)
    bid = bs.create_post(topic="Raft consensus", slug="raft-consensus", blog_type="architecture")
    for st in ("researching", "visuals", "coding", "writing", "editing", "ready"):
        bs.move(bid, st)
    assert bs.get_post(bid)["status"] == "ready"

    # Invalid status
    with pytest.raises(Validation):
        bs.move(bid, "invalid_status")

    # Updating content
    bs.update_post(
        bid,
        title="Deep Dive: Raft Consensus in Distributed Systems",
        research_summary="Researched 5 tracks on Raft consensus...",
        visual_prompts={"banner": "Isometric 3D cluster nodes", "hld": "Leader-follower state machine"},
        code_snippets=[{"lang": "go", "code": "type Node struct {}"}],
        final_markdown="# Deep Dive: Raft Consensus\n\nContent...",
    )
    updated = bs.get_post(bid)
    assert updated["title"] == "Deep Dive: Raft Consensus in Distributed Systems"
    assert "banner" in updated["visual_prompts"]
    assert len(updated["code_snippets"]) == 1
    assert updated["final_markdown"].startswith("# Deep Dive")


def test_missing_post_raises_not_found(tmp_path):
    bs, _ = make(tmp_path)
    with pytest.raises(NotFound):
        bs.get_post("nonexistent_id")


def test_terminal_states_cannot_be_left(tmp_path):
    from kai.errors import Conflict

    bs, _ = make(tmp_path)
    bid = bs.create_post(topic="t", slug="t")
    bs.move(bid, "researching")
    bs.move(bid, "cancelled")
    with pytest.raises(Conflict):
        bs.move(bid, "visuals")            # a stray stage of a cancelled run must not revive it
    assert bs.get_post(bid)["status"] == "cancelled"


def test_mark_interrupted_only_touches_active(tmp_path):
    bs, _ = make(tmp_path)
    a = bs.create_post(topic="a", slug="a")
    bs.move(a, "writing")
    done = bs.create_post(topic="d", slug="d")
    bs.move(done, "ready")
    assert bs.mark_interrupted() == 1
    assert bs.get_post(a)["status"] == "interrupted"
    assert bs.get_post(a)["error"] == "app restarted"
    assert bs.get_post(done)["status"] == "ready"


def test_stage_checkpoints_and_reopen(tmp_path):
    bs, _ = make(tmp_path)
    bid = bs.create_post(topic="a", slug="a")
    bs.mark_stage_done(bid, "researching")
    bs.mark_stage_done(bid, "researching")      # idempotent
    bs.mark_stage_done(bid, "visuals")
    assert bs.get_post(bid)["stage_done"] == ["researching", "visuals"]
    bs.move(bid, "failed", error="boom")
    bs.reopen(bid)                              # resume: back to scoping, error cleared, checkpoints kept
    p = bs.get_post(bid)
    assert (p["status"], p["error"], p["stage_done"]) == ("scoping", "", ["researching", "visuals"])
    bs.set_step(bid, "Researching sources")
    assert bs.get_post(bid)["step"] == "Researching sources"
