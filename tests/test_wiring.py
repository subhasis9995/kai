from kai.__main__ import _build
from kai.claude_llm import ClaudeLLM
from kai.config import Config
from kai.gateway_llm import GatewayLLM
from kai.store import Store


def test_build_routes_thinking_to_claude_and_local_is_router(tmp_path):
    cfg = Config(home=tmp_path)
    lib, ap, orch = _build(cfg, Store(tmp_path / "k.db"))
    # ADR-015 / PO-51: the task path thinks through the one brain; the brain's model door is still the gateway (heavy kinds -> Claude)
    from kai.onebrain.brain import BrainLLM
    assert isinstance(orch.llm, BrainLLM) and isinstance(orch.llm.claude, ClaudeLLM)
    assert isinstance(orch.llm._brain.llm, GatewayLLM)
    assert orch.soft_exe is not None and orch.evidence is not None
    assert (tmp_path / "workspace" / ".git").exists()


def test_build_wires_task_isolation_hooks(tmp_path):
    _, _, orch = _build(Config(home=tmp_path), Store(tmp_path / "k.db"))
    assert orch.on_start is not None and orch.on_finish is not None
