import subprocess

import pytest

from kai.fit import estimate_fit, measured_fit
from kai.hardware import detect_hardware

GB = 1_000_000_000  # ollama reports decimal GB

# The real machine this was calibrated on: RTX 3060 Laptop, 6 GB VRAM, ~31 GB RAM.
HW = {"gpu": {"name": "RTX 3060 Laptop", "vram_total_mb": 6144, "vram_used_mb": 700, "vram_free_mb": 5444},
      "ram_total_gb": 31.3, "ram_free_gb": 18.0, "cpu_threads": 16}
NO_GPU = {"gpu": None, "ram_total_gb": 16.0, "ram_free_gb": 9.0, "cpu_threads": 8}


def fake_run(out, rc=0):
    def run(cmd, timeout=10):
        return subprocess.CompletedProcess(cmd, rc, out, "")
    return run


def test_detect_parses_nvidia_smi():
    hw = detect_hardware(run=fake_run("NVIDIA GeForce RTX 3060 Laptop GPU, 6144, 4610, 1300\n"),
                         ram=lambda: (31.3, 18.0), threads=lambda: 16)
    assert hw["gpu"] == {"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "vram_total_mb": 6144,
                         "vram_used_mb": 4610, "vram_free_mb": 1300, "count": 1}
    assert hw["ram_total_gb"] == 31.3 and hw["cpu_threads"] == 16


def test_detect_without_nvidia_smi():
    def boom(cmd, timeout=10):
        raise FileNotFoundError("nvidia-smi")
    hw = detect_hardware(run=boom, ram=lambda: (16, 9), threads=lambda: 8)
    assert hw["gpu"] is None and hw["ram_total_gb"] == 16


def test_detect_bad_output_means_no_gpu():
    assert detect_hardware(run=fake_run("garbage"), ram=lambda: (1, 1), threads=lambda: 1)["gpu"] is None
    assert detect_hardware(run=fake_run("", rc=9), ram=lambda: (1, 1), threads=lambda: 1)["gpu"] is None


def test_detect_multi_gpu_uses_first_and_counts():
    hw = detect_hardware(run=fake_run("GPU A, 8192, 100, 8000\nGPU B, 4096, 0, 4096\n"), ram=lambda: (1, 1), threads=lambda: 1)
    assert hw["gpu"]["name"] == "GPU A" and hw["gpu"]["count"] == 2


def test_small_model_fits_gpu():
    f = estimate_fit(int(2.5 * GB), HW)          # qwen3:4b-instruct: measured 100% GPU
    assert f["verdict"] == "gpu" and f["gpu_pct"] == 100 and "GPU" in f["label"]


def test_calibration_gemma4_12b_spills_like_the_real_machine():
    f = estimate_fit(int(7.6 * GB), HW)          # measured on this machine: ~46% GPU / 54% CPU
    assert f["verdict"] == "partial" and 35 <= f["gpu_pct"] <= 65


def test_calibration_needed_memory_close_to_measured():
    assert 3.3 <= estimate_fit(int(2.5 * GB), HW)["needed_gb"] <= 4.3      # ollama ps showed 3.9 GB
    assert 8.3 <= estimate_fit(int(7.6 * GB), HW)["needed_gb"] <= 9.9      # ollama ps showed 8.9 GB


def test_mid_model_is_partial_and_labelled_slow():
    f = estimate_fit(int(9.3 * GB), HW)          # qwen3:14b
    assert f["verdict"] == "partial" and f["gpu_pct"] < 60 and f["speed"] in ("slow", "very slow")


def test_huge_model_too_big():
    f = estimate_fit(int(60 * GB), HW)
    assert f["verdict"] == "too_big"


def test_no_gpu_small_model_runs_on_cpu():
    f = estimate_fit(int(2.5 * GB), NO_GPU)
    assert f["verdict"] == "cpu" and f["gpu_pct"] == 0


def test_no_gpu_huge_model_too_big():
    assert estimate_fit(int(30 * GB), NO_GPU)["verdict"] == "too_big"


def test_reclaim_counts_vram_held_by_already_loaded_model():
    busy = {**HW, "gpu": {**HW["gpu"], "vram_free_mb": 1200}}   # ollama has another model loaded
    assert estimate_fit(int(2.5 * GB), busy)["verdict"] in ("partial", "cpu")
    assert estimate_fit(int(2.5 * GB), busy, reclaim_mb=4200)["verdict"] == "gpu"


def test_larger_context_needs_more_memory():
    a = estimate_fit(int(4 * GB), HW, ctx=4096)["needed_gb"]
    b = estimate_fit(int(4 * GB), HW, ctx=32768)["needed_gb"]
    assert b > a


def test_unknown_size_gives_unknown_verdict():
    assert estimate_fit(0, HW)["verdict"] == "unknown"
    assert estimate_fit(None, HW)["verdict"] == "unknown"


@pytest.mark.parametrize("size_vram,total,verdict,pct", [
    (3_900_000_000, 3_900_000_000, "gpu", 100),
    (4_100_000_000, 8_900_000_000, "partial", 46),
    (0, 5_000_000_000, "cpu", 0),
])
def test_measured_fit_from_ollama_ps(size_vram, total, verdict, pct):
    f = measured_fit(size_vram, total)
    assert f["verdict"] == verdict and f["gpu_pct"] == pct and f["measured"] is True


def test_measured_fit_needs_loaded_model():
    assert measured_fit(0, 0) is None
