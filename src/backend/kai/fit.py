"""Will this model run fast on THIS machine?

Calibrated on the real box (RTX 3060 Laptop 6 GB): qwen3:4b-instruct (2.5 GB file) loads as 3.9 GB, 100% GPU;
gemma4:12b (7.6 GB file) loads as 8.9 GB, ~46% GPU / 54% CPU and is many times slower. Estimates are
deliberately a little conservative; for models that are already loaded we show the MEASURED split instead.
"""
GIB = 1024 ** 3
MARGIN_GIB = 0.4     # VRAM kept free for the desktop / driver


def needed_gib(size_bytes: int, ctx: int = 8192) -> float:
    """Weights x1.15 (runtime buffers) + KV cache (~0.6 GiB per 8k context) + fixed overhead."""
    return size_bytes / GIB * 1.15 + 0.6 * (ctx / 8192) + 0.3


def _speed(pct: int) -> str:
    if pct >= 98:
        return "fast"
    if pct >= 75:
        return "ok"
    if pct >= 35:
        return "slow"
    return "very slow"


def _label(verdict: str, pct: int) -> str:
    return {"gpu": "Fits GPU (fast)",
            "partial": f"{pct}% GPU / {100 - pct}% CPU ({_speed(pct)})",
            "cpu": "CPU only (slow)",
            "too_big": "Too large for this machine",
            "unknown": "Size unknown"}[verdict]


def _result(verdict, pct, need, measured=False):
    return {"verdict": verdict, "gpu_pct": pct, "needed_gb": round(need, 1), "speed": _speed(pct) if verdict != "too_big" else "none",
            "label": _label(verdict, pct), "measured": measured}


def estimate_fit(size_bytes, hw: dict, ctx: int = 8192, reclaim_mb: int = 0) -> dict:
    """reclaim_mb = VRAM currently held by models Ollama would swap out (counts as available)."""
    if not size_bytes:
        return _result("unknown", 0, 0)
    need = needed_gib(size_bytes, ctx)
    ram_free = hw.get("ram_free_gb", 0) * 0.85
    gpu = hw.get("gpu")
    if not gpu:
        return _result("cpu", 0, need) if need <= ram_free else _result("too_big", 0, need)
    usable = min((gpu["vram_free_mb"] + reclaim_mb) / 1024 - MARGIN_GIB, gpu["vram_total_mb"] / 1024 * 0.95)
    usable = max(usable, 0.0)
    if need <= usable:
        return _result("gpu", 100, need)
    if need <= usable + ram_free:
        pct = int(round(100 * usable / need))
        return _result("partial" if pct >= 10 else "cpu", pct if pct >= 10 else 0, need)
    return _result("too_big", 0, need)


def measured_fit(size_vram: int, loaded_size: int):
    """Real split for a model that is currently loaded (`ollama ps`). None if not loaded."""
    if not loaded_size:
        return None
    pct = int(round(100 * size_vram / loaded_size))
    verdict = "gpu" if pct >= 98 else "cpu" if pct < 5 else "partial"
    return {"verdict": verdict, "gpu_pct": 100 if verdict == "gpu" else pct if verdict == "partial" else 0,
            "needed_gb": round(loaded_size / GIB, 1), "speed": _speed(pct),
            "label": _label(verdict, pct), "measured": True}
