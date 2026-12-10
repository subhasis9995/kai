"""Image generation and media synthesis tests (A-DK2)."""
from pathlib import Path

import pytest

from kai.desktop.imagegen import ImageGenService, register_imagegen_tools
from kai.errors import Validation
from kai.executor import Executor
from kai.policy import Ctx
from kai.receipts import Receipts
from kai.reviews import Reviews
from kai.store import Store
from kai.tools_registry import ToolRegistry


class MockLedger:
    def __init__(self):
        self.recorded = []

    def record_usage(self, service, units, meta=None):
        self.recorded.append((service, units, meta))


def test_imagegen_synthesis(tmp_path):
    output_dir = tmp_path / "images"
    ledger = MockLedger()
    service = ImageGenService(ledger=ledger, output_dir=output_dir)

    res = service.generate("A majestic mountain landscape at sunrise", width=256, height=256)
    assert res["width"] == 256
    assert res["height"] == 256
    assert Path(res["path"]).is_file()
    assert len(ledger.recorded) == 1
    assert ledger.recorded[0][0] == "imagegen"
    assert ledger.recorded[0][1] == 10


def test_imagegen_empty_prompt_validation():
    service = ImageGenService()
    with pytest.raises(Validation, match="cannot be empty"):
        service.generate("")


def test_imagegen_tool_execution(tmp_path):
    store = Store(str(tmp_path / "store.db"))
    reviews = Reviews(store)
    receipts = Receipts(store)
    reg = ToolRegistry()
    service = ImageGenService(output_dir=tmp_path / "out")

    register_imagegen_tools(reg, service)
    executor = Executor(reg, reviews, receipts)

    assert reg.has("image_generate")

    ctx = Ctx(actor="agent:llm", user_text="Create a logo")
    res = executor.execute("image_generate", {"prompt": "Modern logo for AI company"}, ctx=ctx)
    assert res.status == "ok"
    assert "filename" in res.value


def test_register_imagegen_tools_respects_failing_probe(tmp_path):
    """C-T3 / ADR-008 D5: without a real image backend, image_generate must not be registered - a
    synthetic placeholder image must never be handed to the user as a real generation."""
    reg = ToolRegistry()
    service = ImageGenService(output_dir=tmp_path / "out")

    register_imagegen_tools(reg, service, probe=lambda: False)

    assert not reg.has("image_generate")
    assert "image_generate" in reg.degraded()


def test_register_imagegen_tools_with_passing_probe_registers_normally(tmp_path):
    reg = ToolRegistry()
    service = ImageGenService(output_dir=tmp_path / "out")

    register_imagegen_tools(reg, service, probe=lambda: True)

    assert reg.has("image_generate")
    assert reg.degraded() == {}
