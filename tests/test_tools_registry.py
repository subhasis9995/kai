import pytest
from pydantic import BaseModel

from kai.errors import NotFound, Validation
from kai.tools_registry import Risk, Tool, ToolRegistry, Untrusted

pytestmark = pytest.mark.fast


class Echo(BaseModel):
    text: str


def mk(name="echo", risk=Risk.READ, **kw):
    return Tool(name, "echo tool", Echo, risk, lambda text: text.upper(), **kw)


def test_register_get_call():
    r = ToolRegistry()
    r.register(mk())
    assert r.has("echo") and r.call("echo", {"text": "hi"}) == "HI"


def test_unregistered_call_raises():
    with pytest.raises(NotFound):
        ToolRegistry().call("nope", {})


def test_duplicate_and_bad_name():
    r = ToolRegistry()
    r.register(mk())
    with pytest.raises(Validation):
        r.register(mk())
    r.register(mk(risk=Risk.WRITE_LOCAL), replace=True)
    with pytest.raises(Validation):
        r.register(mk(name="bad name!"))


def test_schema_validation_error_is_typed():
    r = ToolRegistry()
    r.register(mk())
    with pytest.raises(Validation):
        r.call("echo", {})


def test_untrusted_output_is_wrapped():
    r = ToolRegistry()
    r.register(mk(untrusted_output=True))
    out = r.call("echo", {"text": "x"})
    assert isinstance(out, Untrusted) and out.source == "echo" and str(out) == "X"


def test_list_by_risk_and_schema_export():
    r = ToolRegistry()
    r.register(mk("a", Risk.READ))
    r.register(mk("b", Risk.WRITE_EXTERNAL))
    assert [t.name for t in r.list(Risk.WRITE_LOCAL)] == ["a"]
    s = {x["name"]: x for x in r.schemas()}
    assert s["b"]["risk"] == "WRITE_EXTERNAL" and "properties" in s["a"]["parameters"]


# ---- capability probes (C-T3 / ADR-008 D5): a tool that cannot really work is never registered.
def test_register_with_failing_probe_is_not_registered():
    r = ToolRegistry()
    out = r.register(mk(), probe=lambda: False, degraded_reason="no backend available")
    assert out is None
    assert not r.has("echo")
    assert r.degraded() == {"echo": "no backend available"}


def test_register_with_passing_probe_registers_normally():
    r = ToolRegistry()
    out = r.register(mk(), probe=lambda: True, degraded_reason="unused")
    assert out is not None
    assert r.has("echo")
    assert r.degraded() == {}


def test_register_without_probe_is_unaffected():
    r = ToolRegistry()
    r.register(mk())
    assert r.has("echo")
    assert r.degraded() == {}


def test_failing_probe_with_no_reason_gets_a_default_message():
    r = ToolRegistry()
    r.register(mk(), probe=lambda: False)
    assert r.degraded()["echo"]  # non-empty default reason


def test_reregistering_with_passing_probe_clears_degraded_entry():
    r = ToolRegistry()
    r.register(mk(), probe=lambda: False, degraded_reason="not ready yet")
    assert "echo" in r.degraded()
    r.register(mk(), probe=lambda: True, replace=True)
    assert r.has("echo")
    assert "echo" not in r.degraded()


def test_probe_exception_is_treated_as_failure_not_a_crash():
    r = ToolRegistry()

    def boom():
        raise RuntimeError("backend check blew up")

    out = r.register(mk(), probe=boom, degraded_reason="backend check failed")
    assert out is None
    assert not r.has("echo")
    assert r.degraded() == {"echo": "backend check failed"}


def test_effective_merges_tags_from_tags_fn():
    t = mk(tags=("static_tag",), tags_fn=lambda args: ("dynamic_tag", "static_tag"))
    eff = t.effective({"text": "hello"})
    assert eff.tags == ("static_tag", "dynamic_tag")
    # original remains unchanged
    assert t.tags == ("static_tag",)
    assert eff is not t


def test_effective_failing_tags_fn_defaults_to_unisolated():
    def broken(args):
        raise ValueError("broken tags_fn")

    t = mk(tags=("read",), tags_fn=broken)
    eff = t.effective({"text": "hello"})
    assert "unisolated" in eff.tags
    assert "read" in eff.tags
    assert t.tags == ("read",)
    assert eff is not t


def test_effective_always_returns_copy():
    t = mk(tags=("tag1",))
    eff = t.effective({})
    assert eff is not t
    assert eff.tags == ("tag1",)
