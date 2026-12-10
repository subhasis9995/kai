import subprocess

import httpx
import pytest

from kai.hardware import detect_cuda_version, detect_hardware
from kai.llamacpp import DOWNLOAD_PREFIX, find_release, pick_variants, plan_install

NVIDIA = {"name": "NVIDIA GeForce RTX 3060 Laptop GPU", "vram_total_mb": 6144, "vram_used_mb": 700, "vram_free_mb": 5444}


def hw(cuda=None, gpu=NVIDIA):
    return {"gpu": gpu, "cuda_version": cuda, "ram_total_gb": 31.3, "ram_free_gb": 18.0, "cpu_threads": 16}


def fake_run(out, rc=0):
    async def run(cmd, timeout=10):
        return subprocess.CompletedProcess(cmd, rc, out, "")
    return run


# ------------------------------------------------------------------ CUDA detection
async def test_detect_cuda_version_from_nvidia_smi_header():
    out = "| NVIDIA-SMI 592.82   Driver Version: 592.82   CUDA Version: 13.1     |"
    assert await detect_cuda_version(run=fake_run(out)) == 13.1


async def test_detect_cuda_version_missing_or_failing():
    assert await detect_cuda_version(run=fake_run("no such header")) is None
    assert await detect_cuda_version(run=fake_run("", rc=9)) is None

    async def boom(cmd, timeout=10):
        raise FileNotFoundError("nvidia-smi")
    assert await detect_cuda_version(run=boom) is None


async def test_detect_hardware_includes_cuda_version():
    out = "GPU A, 6144, 100, 6000\n| CUDA Version: 13.1 |"
    h = await detect_hardware(run=fake_run(out), ram=lambda: (31.3, 18.0), threads=lambda: 16)
    assert h["cuda_version"] == 13.1 and h["gpu"]["name"] == "GPU A"


# ---------------------------------------------------------------- variant picker
def names(h):
    return [v["variant"] for v in pick_variants(h)]


def test_this_machine_gets_cuda_12_4_first_then_vulkan_then_cpu():
    assert names(hw(13.1)) == ["cuda-12.4", "vulkan", "cpu"]      # driver supports CUDA 13.1 -> the 13.4 build is too new


def test_newer_driver_prefers_cuda_13_4():
    assert names(hw(13.4)) == ["cuda-13.4", "cuda-12.4", "vulkan", "cpu"]


def test_old_driver_falls_back_to_vulkan():
    assert names(hw(11.8)) == ["vulkan", "cpu"]


def test_gpu_without_cuda_info_uses_vulkan():
    assert names(hw(None)) == ["vulkan", "cpu"]


def test_no_gpu_is_cpu_only():
    assert names(hw(None, gpu=None)) == ["cpu"]


def test_first_variant_is_recommended_and_all_have_explanations():
    v = pick_variants(hw(13.1))
    assert [x["recommended"] for x in v] == [True, False, False]
    assert all(x["reason"] for x in v)


# -------------------------------------------------------------- release discovery
def asset(name, size=1000, digest=None):
    return {"name": name, "size": size, "digest": digest or f"sha256:{'a' * 64}",
            "browser_download_url": f"{DOWNLOAD_PREFIX}b11160/{name}"}


def release(tag, assets, draft=False):
    return {"tag_name": tag, "draft": draft, "prerelease": True, "assets": assets}


WIN = [asset("llama-b11160-bin-win-cuda-12.4-x64.zip", 254_600_000), asset("cudart-llama-bin-win-cuda-12.4-x64.zip", 391_400_000),
       asset("llama-b11160-bin-win-vulkan-x64.zip", 32_500_000), asset("llama-b11160-bin-win-cpu-x64.zip", 18_600_000),
       asset("llama-b11160-bin-ubuntu-x64.tar.gz")]


def gh(releases, status=200):
    def h(req):
        assert "releases" in req.url.path
        return httpx.Response(status, json=releases)
    return httpx.AsyncClient(transport=httpx.MockTransport(h))


async def test_find_release_takes_newest_non_draft_with_windows_assets():
    rels = [release("b11162", [], draft=True), release("b11161", [asset("llama-b11161-bin-ubuntu-x64.tar.gz")]),
            release("b11160", WIN), release("b11159", WIN)]
    r = await find_release(gh(rels))
    assert r["tag"] == "b11160"
    a = r["assets"]["llama-b11160-bin-win-vulkan-x64.zip"]
    assert a["size_bytes"] == 32_500_000 and a["sha256"] == "a" * 64 and a["url"].startswith(DOWNLOAD_PREFIX)


async def test_find_release_errors_are_readable():
    with pytest.raises(RuntimeError, match="GitHub"):
        await find_release(gh([], status=500))
    with pytest.raises(RuntimeError, match="no llama.cpp release"):
        await find_release(gh([release("b1", [asset("x-ubuntu.tar.gz")])]))

    def boom(req):
        raise httpx.ConnectError("offline")
    with pytest.raises(RuntimeError, match="GitHub"):
        await find_release(httpx.AsyncClient(transport=httpx.MockTransport(boom)))


# ------------------------------------------------------------------ install plan
REL = {"tag": "b11160", "assets": {a["name"]: {"size_bytes": a["size"], "sha256": a["digest"].split(":")[1],
                                                "url": a["browser_download_url"]} for a in WIN}}


def test_plan_cuda_includes_cudart_runtime_and_totals():
    p = plan_install(REL, "cuda-12.4")
    assert [a["name"] for a in p["assets"]] == ["llama-b11160-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"]
    assert p["total_bytes"] == 254_600_000 + 391_400_000 and p["tag"] == "b11160" and p["variant"] == "cuda-12.4"


def test_plan_vulkan_and_cpu_are_single_zip():
    assert [a["name"] for a in plan_install(REL, "vulkan")["assets"]] == ["llama-b11160-bin-win-vulkan-x64.zip"]
    assert len(plan_install(REL, "cpu")["assets"]) == 1


def test_plan_unknown_variant_or_missing_asset():
    with pytest.raises(LookupError):
        plan_install(REL, "cuda-13.4")   # not in this release
    with pytest.raises(LookupError):
        plan_install(REL, "quantum")


def test_plan_refuses_urls_outside_the_official_repo():
    bad = {**REL, "assets": {**REL["assets"], "llama-b11160-bin-win-vulkan-x64.zip":
                             {**REL["assets"]["llama-b11160-bin-win-vulkan-x64.zip"], "url": "https://evil.example/x.zip"}}}
    with pytest.raises(ValueError, match="official"):
        plan_install(bad, "vulkan")


def test_plan_refuses_assets_without_a_published_checksum():
    noc = {**REL, "assets": {**REL["assets"], "llama-b11160-bin-win-cpu-x64.zip":
                             {**REL["assets"]["llama-b11160-bin-win-cpu-x64.zip"], "sha256": None}}}
    with pytest.raises(ValueError, match="checksum"):
        plan_install(noc, "cpu")
