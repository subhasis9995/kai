import hashlib
import shutil
import zipfile

import httpx
import pytest

from kai.downloader import DownloadError, check_url, download_file, safe_extract

ALLOW = ("https://github.com/ggml-org/llama.cpp/releases/download/", "https://huggingface.co/")
URL = "https://github.com/ggml-org/llama.cpp/releases/download/b1/x.zip"
DATA = bytes(range(256)) * 400            # 102,400 bytes
SHA = hashlib.sha256(DATA).hexdigest()


class Server:
    """Fake file server with HTTP Range support. Records the Range headers it saw."""

    def __init__(self, data=DATA, honor_range=True, status=200, redirect_to=None):
        self.data, self.honor_range, self.status, self.redirect_to = data, honor_range, status, redirect_to
        self.ranges = []

    def __call__(self, req):
        if self.redirect_to and req.url.host != httpx.URL(self.redirect_to).host:
            return httpx.Response(302, headers={"location": self.redirect_to})
        if self.status != 200:
            return httpx.Response(self.status)
        rng = req.headers.get("range")
        self.ranges.append(rng)
        if rng and self.honor_range:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(self.data):
                return httpx.Response(416)
            return httpx.Response(206, content=self.data[start:],
                                  headers={"content-range": f"bytes {start}-{len(self.data) - 1}/{len(self.data)}"})
        return httpx.Response(200, content=self.data)


def client(server):
    return httpx.AsyncClient(transport=httpx.MockTransport(server), follow_redirects=True)


async def run(server, dest, **kw):
    kw.setdefault("allow", ALLOW)
    kw.setdefault("chunk", 10_000)
    return [e async for e in download_file(client(server), URL, dest, **kw)]


async def test_full_download_verifies_and_reports_progress(tmp_path):
    dest = tmp_path / "x.zip"
    ev = await run(Server(), dest, sha256=SHA, size=len(DATA))
    assert dest.read_bytes() == DATA and not (tmp_path / "x.zip.part").exists()
    done = [e["completed"] for e in ev if "completed" in e]
    assert done == sorted(done) and done[-1] == len(DATA) and ev[-1]["status"] == "success"
    assert all(e["total"] == len(DATA) for e in ev if "total" in e)


async def test_resume_uses_range_and_produces_identical_file(tmp_path):
    dest = tmp_path / "x.zip"
    (tmp_path / "x.zip.part").write_bytes(DATA[:30_000])
    s = Server()
    await run(s, dest, sha256=SHA)
    assert s.ranges == ["bytes=30000-"] and dest.read_bytes() == DATA


async def test_server_ignoring_range_restarts_cleanly(tmp_path):
    dest = tmp_path / "x.zip"
    (tmp_path / "x.zip.part").write_bytes(b"garbage-from-an-old-attempt")
    await run(Server(honor_range=False), dest, sha256=SHA)
    assert dest.read_bytes() == DATA


async def test_oversized_or_stale_part_file_restarts(tmp_path):
    dest = tmp_path / "x.zip"
    (tmp_path / "x.zip.part").write_bytes(DATA + b"extra")       # server answers 416
    await run(Server(), dest, sha256=SHA)
    assert dest.read_bytes() == DATA


async def test_checksum_mismatch_deletes_everything_and_fails(tmp_path):
    dest = tmp_path / "x.zip"
    with pytest.raises(DownloadError, match="checksum"):
        await run(Server(), dest, sha256="0" * 64)
    assert not dest.exists() and not (tmp_path / "x.zip.part").exists()


async def test_size_mismatch_fails(tmp_path):
    with pytest.raises(DownloadError, match="size"):
        await run(Server(), tmp_path / "x.zip", size=len(DATA) + 1)
    assert not (tmp_path / "x.zip").exists()


async def test_http_error_is_a_readable_failure(tmp_path):
    with pytest.raises(DownloadError, match="404"):
        await run(Server(status=404), tmp_path / "x.zip")


@pytest.mark.parametrize("bad", ["http://github.com/ggml-org/llama.cpp/releases/download/b1/x.zip",
                                 "https://evil.example/ggml-org/llama.cpp/releases/download/b1/x.zip",
                                 "https://github.com/someone-else/llama.cpp/releases/download/b1/x.zip",
                                 "file:///c:/windows/system32/x.zip", "ftp://huggingface.co/x"])
async def test_disallowed_urls_never_touch_the_network(tmp_path, bad):
    def boom(req):
        raise AssertionError("network must not be used")
    with pytest.raises(ValueError):
        [e async for e in download_file(httpx.AsyncClient(transport=httpx.MockTransport(boom)), bad, tmp_path / "x", allow=ALLOW)]


def test_check_url_accepts_official_prefixes():
    check_url(URL, ALLOW)
    check_url("https://huggingface.co/unsloth/x-GGUF/resolve/main/m.gguf", ALLOW)


async def test_redirect_to_untrusted_host_is_refused(tmp_path):
    s = Server(redirect_to="https://evil.example/payload.zip")
    with pytest.raises(DownloadError, match="untrusted"):
        await run(s, tmp_path / "x.zip")
    assert not (tmp_path / "x.zip").exists()


async def test_redirect_to_github_cdn_is_allowed(tmp_path):
    s = Server(redirect_to="https://release-assets.githubusercontent.com/some/asset")
    await run(s, tmp_path / "x.zip", sha256=SHA)
    assert (tmp_path / "x.zip").read_bytes() == DATA


async def test_closing_the_generator_keeps_the_part_file_for_resume(tmp_path):
    dest = tmp_path / "x.zip"
    gen = download_file(client(Server()), URL, dest, allow=ALLOW, chunk=10_000).__aiter__()
    await gen.__anext__(), await gen.__anext__()
    await gen.aclose()                                                 # user pressed Cancel
    part = tmp_path / "x.zip.part"
    assert part.exists() and 0 < part.stat().st_size < len(DATA) and not dest.exists()
    await run(Server(), dest, sha256=SHA)                               # resume finishes it
    assert dest.read_bytes() == DATA


async def test_not_enough_disk_space_fails_before_downloading(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100, 100, 50))
    with pytest.raises(DownloadError, match="disk space"):
        await run(Server(), tmp_path / "x.zip", size=len(DATA))


async def test_existing_valid_destination_is_not_downloaded_again(tmp_path):
    dest = tmp_path / "x.zip"
    dest.write_bytes(DATA)
    s = Server()
    ev = await run(s, dest, sha256=SHA, size=len(DATA))
    assert s.ranges == [] and ev[-1]["status"] == "success"


# ------------------------------------------------------------------ safe extraction
def make_zip(path, files):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)


def test_safe_extract_writes_files_and_nested_dirs(tmp_path):
    z = tmp_path / "a.zip"
    make_zip(z, {"llama-server.exe": b"MZ", "bin/ggml.dll": b"dll", "docs/readme.txt": b"hi"})
    out = safe_extract(z, tmp_path / "out")
    assert (tmp_path / "out" / "llama-server.exe").read_bytes() == b"MZ"
    assert (tmp_path / "out" / "bin" / "ggml.dll").exists() and len(out) == 3


@pytest.mark.parametrize("evil", ["../evil.txt", "..\\evil.txt", "/abs/evil.txt", "C:/evil.txt", "a/../../evil.txt", "C:\\evil.txt"])
def test_zip_slip_paths_are_rejected_and_nothing_is_written(tmp_path, evil):
    z = tmp_path / "a.zip"
    make_zip(z, {"ok.txt": b"fine", evil: b"pwned"})
    with pytest.raises(DownloadError, match="unsafe"):
        safe_extract(z, tmp_path / "out")
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())


def test_zip_bomb_guard(tmp_path):
    z = tmp_path / "a.zip"
    make_zip(z, {"big.bin": b"0" * 5000})
    with pytest.raises(DownloadError, match="too large"):
        safe_extract(z, tmp_path / "out", max_bytes=1000)


def test_corrupt_zip_is_a_download_error(tmp_path):
    z = tmp_path / "a.zip"
    z.write_bytes(b"this is not a zip")
    with pytest.raises(DownloadError, match="zip"):
        safe_extract(z, tmp_path / "out")


async def test_legacy_sync_client_still_works_via_thread_hop(tmp_path):
    sync = httpx.Client(transport=httpx.MockTransport(Server()), follow_redirects=True)
    ev = [e async for e in download_file(sync, URL, tmp_path / "x.zip", allow=ALLOW, chunk=10_000, sha256=SHA)]
    assert ev[-1] == {"status": "success"} and (tmp_path / "x.zip").read_bytes() == DATA


async def test_timeout_is_a_download_error(tmp_path):
    def slow(req):
        raise httpx.ReadTimeout("slow")
    c = httpx.AsyncClient(transport=httpx.MockTransport(slow))
    with pytest.raises(DownloadError, match="timed out"):
        [e async for e in download_file(c, URL, tmp_path / "x.zip", allow=ALLOW)]


async def test_cancelling_the_task_keeps_part_file(tmp_path):
    import asyncio
    seen = asyncio.Event()

    async def consume():
        async for _e in download_file(client(Server()), URL, tmp_path / "x.zip", allow=ALLOW, chunk=10_000):
            seen.set()
            await asyncio.sleep(30)
    t = asyncio.create_task(consume())
    await seen.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    assert (tmp_path / "x.zip.part").exists()
