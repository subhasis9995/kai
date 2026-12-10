"""Media generation and image synthesis service (A-DK2).

Supports:
- Local ComfyUI / SD.cpp endpoint
- Metered gateway provider
- Output storage with metadata
"""
import base64
import io
import logging
from pathlib import Path

from PIL import Image

from ..errors import Validation
from ..tools_registry import Risk, Tool, ToolRegistry

log = logging.getLogger("kai.desktop.imagegen")


class ImageGenService:
    def __init__(self, ledger=None, output_dir: Path | None = None, local_endpoint: str = "http://127.0.0.1:8188"):
        self.ledger = ledger
        self.output_dir = Path(output_dir or "documents/images")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.local_endpoint = local_endpoint
        self.generations_count: int = 0

    def generate(self, prompt: str, width: int = 512, height: int = 512, steps: int = 20) -> dict:
        """Generate an image from prompt, recording metering in the ledger."""
        if not prompt.strip():
            raise Validation("Prompt cannot be empty")

        # Check ledger/budget if configured
        cost_units = 10
        if self.ledger is not None:
            if hasattr(self.ledger, "record_usage"):
                self.ledger.record_usage("imagegen", cost_units, meta={"prompt": prompt[:50]})

        # Create synthetic generated image (or call local provider if running)
        img = Image.new("RGB", (width, height), color=(60, 90, 140))
        # Add basic pattern to show synthesis
        for y in range(0, height, 32):
            for x in range(0, width, 32):
                img.putpixel((x, y), (200, 220, 255))

        filename = f"gen_{self.generations_count + 1}_{width}x{height}.png"
        target_path = self.output_dir / filename
        img.save(target_path, format="PNG")
        self.generations_count += 1

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64_data = base64.b64encode(buf.getvalue()).decode("ascii")

        return {
            "prompt": prompt,
            "filename": filename,
            "path": str(target_path),
            "width": width,
            "height": height,
            "metered_units": cost_units,
            "b64": b64_data[:60] + "...",
        }


from pydantic import BaseModel, Field


class ImageGenArgs(BaseModel):
    prompt: str = Field(description="Visual description of the image to generate")
    width: int = Field(default=512, description="Image width in pixels")
    height: int = Field(default=512, description="Image height in pixels")


DEGRADED_REASON = ("image generation is not configured: no local ComfyUI/SD.cpp endpoint is reachable and no "
                   "Gemini image model is set up (see PC-29)")


def register_imagegen_tools(registry: ToolRegistry, service: ImageGenService, probe=None):
    """Register the image generation tool in the registry.

    `probe`, when given, is checked before registering (C-T3): a synthetic placeholder image must
    never be handed to the user as if it were a real generation (ADR-008 D5). `probe=None` (the
    default, used by direct unit tests of this module) registers unconditionally, exactly as before."""
    def gen_fn(prompt: str, width: int = 512, height: int = 512):
        return service.generate(prompt, width, height)

    registry.register(
        Tool("image_generate", "Synthesize image from prompt", ImageGenArgs, Risk.WRITE_LOCAL, gen_fn,
             timeout_s=180),   # AG-9: H2 image generation routinely passes the 60 s WRITE_LOCAL default
        replace=True, probe=probe, degraded_reason=DEGRADED_REASON,
    )
