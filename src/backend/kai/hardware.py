"""Hardware detection (GPU via nvidia-smi, RAM via psutil). Every failure degrades to 'no GPU', never raises."""
import logging
import os
import re
import subprocess

import psutil

from . import aio
from .errors import AppError
from .llm import acall, aw

log = logging.getLogger("kai.hardware")

_QUERY = ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"]


async def _run(cmd, timeout=10):  # noqa: ASYNC109 - forwarded to the transport, not a manual deadline
    """Run nvidia-smi without blocking the loop (killed on timeout/cancel). Raises AppError/Timeout on failure."""
    return await aio.run_process(cmd, timeout=timeout)


def _ram():
    m = psutil.virtual_memory()
    return round(m.total / 1024 ** 3, 1), round(m.available / 1024 ** 3, 1)


@aio.dual
async def detect_cuda_version(run=_run):
    """Highest CUDA version the installed NVIDIA driver supports (from the plain `nvidia-smi` header)."""
    try:
        r = await aw(run(["nvidia-smi"], 10))
        m = re.search(r"CUDA Version:\s*([0-9]+\.[0-9]+)", r.stdout or "") if r.returncode == 0 else None
        return float(m.group(1)) if m else None
    except (OSError, subprocess.SubprocessError, AppError, ValueError):
        return None


@aio.dual
async def detect_hardware(run=_run, ram=_ram, threads=os.cpu_count) -> dict:
    """GPU / RAM / CPU snapshot; never raises (every failure degrades to "no GPU"). Cancellation propagates."""
    gpu = None
    try:
        r = await aw(run(_QUERY, 10))
        rows = [ln for ln in (r.stdout or "").splitlines() if ln.strip()] if r.returncode == 0 else []
        parsed = []
        for ln in rows:
            parts = [p.strip() for p in ln.split(",")]
            if len(parts) == 4 and all(p.isdigit() for p in parts[1:]):
                parsed.append({"name": parts[0], "vram_total_mb": int(parts[1]),
                               "vram_used_mb": int(parts[2]), "vram_free_mb": int(parts[3])})
        if parsed:
            gpu = {**parsed[0], "count": len(parsed)}
    except (OSError, subprocess.SubprocessError, AppError):
        gpu = None
    try:
        total, free = await acall(ram)
    except Exception:  # noqa: BLE001 - psutil missing / permission
        log.debug("ram probe failed", exc_info=True)
        total, free = 0.0, 0.0
    return {"gpu": gpu, "cuda_version": (await detect_cuda_version(run)) if gpu else None,
            "ram_total_gb": total, "ram_free_gb": free, "cpu_threads": threads() or 1}
