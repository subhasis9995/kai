import hashlib
import io
import json
import zipfile

import httpx
import pytest

from kai.downloader import DownloadError
from kai.llamacpp import DOWNLOAD_PREFIX, RuntimeInstaller

HW = {"gpu": {"name": "NVIDIA RTX 3060", "vram_total_mb": 6144, "vram_used_mb": 700, "vram_free_mb": 5444},
      "cuda_version": 13.1, "ram_total_gb": 31.3, "ram_free_gb": 18.0, "cpu_threads": 16}


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


MAIN = zip_bytes({"llama-server.exe": b"MZ-server", "ggml.dll": b"ggml", "llama.dll": b"llama"})
CUDART = zip_bytes({"cudart64_12.dll": b"cudart", "cublas64_12.dll": b"cublas"})
VULKAN = zip_bytes({"llama-server.exe": b"MZ-vk", "ggml-vulkan.dll": b"vk"})
FILES = {"llama-b1-bin-win-cuda-12.4-x64.zip": MAIN, "cudart-llama-bin-win-cuda-12.4-x64.zip": CUDART,
         "llama-b1-bin-win-vulkan-x64.zip": VULKAN}


class World:
    """Fake GitHub: releases API + asset downloads. Counts calls."""

    def __init__(self, files=FILES, sha_override=None, draft_api_down=False):
        self.files, self.sha_override, self.api_down = files, sha_override or {}, draft_api_down
        self.api_calls = self.downloads = 0

    def release_json(self):
        assets = [{"name": n, "size": len(b), "digest": "sha256:" + self.sha_override.get(n, hashlib.sha256(b).hexdigest()),
                   "browser_download_url": f"{DOWNLOAD_PREFIX}b1/{n}"} for n, b in self.files.items()]
        return [{"tag_name": "b1", "draft": False, "prerelease": True, "assets": assets}]

    def __call__(self, req):
        if req.url.host == "api.github.com":
            self.api_calls += 1
            return httpx.Response(500) if self.api_down else httpx.Response(200, json=self.release_json())
        name = req.url.path.rsplit("/", 1)[1]
        if name in self.files:
            self.downloads += 1
            return httpx.Response(200, content=self.files[name])
        return httpx.Response(404)


async def collect(agen):
    return [x async for x in agen]


def installer(tmp_path, world=None, now=lambda: 1000.0):
    world = world or World()
    inst = RuntimeInstaller(tmp_path / "runtime", httpx.AsyncClient(transport=httpx.MockTransport(world), follow_redirects=True),
                            hw_fn=lambda: HW, now=now)
    return inst, world


async def test_plan_lists_variants_with_sizes_and_recommendation(tmp_path):
    inst, _ = installer(tmp_path)
    p = await inst.plan()
    by = {v["variant"]: v for v in p["variants"]}
    assert p["tag"] == "b1" and [v["variant"] for v in p["variants"]] == ["cuda-12.4", "vulkan", "cpu"]
    assert by["cuda-12.4"]["recommended"] is True and by["cuda-12.4"]["total_bytes"] == len(MAIN) + len(CUDART)
    assert [a["name"] for a in by["cuda-12.4"]["assets"]] == ["llama-b1-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"]
    assert by["vulkan"]["available"] is True
    assert by["cpu"]["available"] is False and by["cpu"]["error"]           # not part of this fake release


async def test_status_before_install(tmp_path):
    inst, _ = installer(tmp_path)
    assert inst.status() == {"installed": False, "tag": None, "variant": None, "path": None, "binary": None}
    assert inst.binary_path() is None


async def test_install_cuda_downloads_verifies_extracts_and_activates(tmp_path):
    inst, world = installer(tmp_path)
    ev = await collect(inst.install("cuda-12.4"))
    assert ev[-1]["status"] == "success" and sum(1 for e in ev if e["status"] == "success") == 1
    assert {e["digest"] for e in ev if "digest" in e} == {"llama-b1-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"}
    st = inst.status()
    assert st["installed"] and st["tag"] == "b1" and st["variant"] == "cuda-12.4"
    exe = inst.binary_path()
    assert exe.name == "llama-server.exe" and exe.read_bytes() == b"MZ-server"
    assert (exe.parent / "cudart64_12.dll").exists() and (exe.parent / "ggml.dll").exists()   # runtime DLLs sit next to the exe
    assert not list((tmp_path / "runtime" / "downloads").glob("*"))                            # zips cleaned up


async def test_install_is_idempotent(tmp_path):
    inst, world = installer(tmp_path)
    await collect(inst.install("vulkan"))
    n = world.downloads
    ev = await collect(inst.install("vulkan"))
    assert world.downloads == n and ev[-1]["status"] == "success"


async def test_switching_variant_keeps_both_and_activates_latest(tmp_path):
    inst, _ = installer(tmp_path)
    await collect(inst.install("cuda-12.4"))
    await collect(inst.install("vulkan"))
    assert inst.status()["variant"] == "vulkan" and inst.binary_path().read_bytes() == b"MZ-vk"
    assert (tmp_path / "runtime" / "llama.cpp" / "b1-cuda-12.4" / "llama-server.exe").exists()


async def test_checksum_mismatch_installs_nothing(tmp_path):
    world = World(sha_override={"llama-b1-bin-win-vulkan-x64.zip": "0" * 64})
    inst, _ = installer(tmp_path, world)
    with pytest.raises(DownloadError, match="checksum"):
        await collect(inst.install("vulkan"))
    assert inst.status()["installed"] is False
    assert not (tmp_path / "runtime" / "llama.cpp" / "b1-vulkan").exists()


async def test_malicious_archive_installs_nothing_and_leaves_no_temp(tmp_path):
    evil = zip_bytes({"llama-server.exe": b"MZ", "../../evil.dll": b"pwned"})
    world = World(files={"llama-b1-bin-win-vulkan-x64.zip": evil})
    inst, _ = installer(tmp_path, world)
    with pytest.raises(DownloadError, match="unsafe"):
        await collect(inst.install("vulkan"))
    assert inst.status()["installed"] is False
    assert not (tmp_path / "evil.dll").exists() and not (tmp_path / "runtime" / "evil.dll").exists()
    assert not list((tmp_path / "runtime" / "llama.cpp").glob("*.tmp"))


async def test_archive_without_the_server_binary_is_rejected(tmp_path):
    world = World(files={"llama-b1-bin-win-vulkan-x64.zip": zip_bytes({"readme.txt": b"nothing useful"})})
    inst, _ = installer(tmp_path, world)
    with pytest.raises(DownloadError, match="llama-server"):
        await collect(inst.install("vulkan"))
    assert inst.status()["installed"] is False


async def test_unknown_variant_is_a_clear_error(tmp_path):
    inst, _ = installer(tmp_path)
    with pytest.raises(RuntimeError, match="cuda-13.4"):
        await collect(inst.install("cuda-13.4"))


async def test_release_lookup_is_cached_within_ttl(tmp_path):
    t = {"now": 1000.0}
    inst, world = installer(tmp_path, now=lambda: t["now"])
    await inst.plan()
    await inst.plan()
    await collect(inst.install("vulkan"))
    assert world.api_calls == 1
    t["now"] += 4000
    await inst.plan()
    assert world.api_calls == 2


async def test_github_down_is_a_readable_error(tmp_path):
    inst, _ = installer(tmp_path, World(draft_api_down=True))
    with pytest.raises(RuntimeError, match="GitHub"):
        await inst.plan()


async def test_status_notices_a_deleted_binary(tmp_path):
    inst, _ = installer(tmp_path)
    await collect(inst.install("vulkan"))
    inst.binary_path().unlink()
    assert inst.status()["installed"] is False and inst.binary_path() is None


async def test_active_pointer_is_plain_json_on_disk(tmp_path):
    inst, _ = installer(tmp_path)
    await collect(inst.install("vulkan"))
    d = json.loads((tmp_path / "runtime" / "llama.cpp" / "active.json").read_text(encoding="utf-8"))
    assert d["tag"] == "b1" and d["variant"] == "vulkan" and d["binary"].endswith("llama-server.exe")
