import hashlib
import json
import os

import httpx
import pytest

from kai.catalog import CatalogError, hf_files
from kai.downloader import DownloadError
from kai.local_models import LocalModels

GGUF = b"GGUF" + bytes(range(200)) * 50
SHA = hashlib.sha256(GGUF).hexdigest()


async def collect(agen):
    return [x async for x in agen]


def lm(tmp_path, client=None, ollama=None):
    return LocalModels(tmp_path / "models", client=client, ollama_dir=ollama)


# --------------------------------------------------------------------------- library
def test_list_shows_only_finished_gguf_files_with_quant(tmp_path):
    m = lm(tmp_path)
    d = tmp_path / "models"
    d.mkdir()
    (d / "Qwen3-4B-Q4_K_M.gguf").write_bytes(b"x" * 2000)
    (d / "plain.gguf").write_bytes(b"y" * 10)
    (d / "half.gguf.part").write_bytes(b"z")
    (d / "notes.txt").write_text("hi")
    rows = m.list()
    assert [r["name"] for r in rows] == ["plain.gguf", "Qwen3-4B-Q4_K_M.gguf"]      # case-insensitive order
    assert rows[1]["quant"] == "Q4_K_M" and rows[1]["size_bytes"] == 2000 and rows[0]["quant"] == ""


def test_list_on_missing_directory_is_empty(tmp_path):
    assert lm(tmp_path).list() == []


@pytest.mark.parametrize("bad", ["../x.gguf", "a/b.gguf", "a\\b.gguf", "C:/x.gguf", "/abs.gguf", "", "x.txt", "..", "a.gguf/../../b.gguf"])
def test_path_of_rejects_anything_but_a_plain_gguf_filename(tmp_path, bad):
    with pytest.raises(ValueError):
        lm(tmp_path).path_of(bad)


def test_path_of_missing_and_present(tmp_path):
    m = lm(tmp_path)
    (tmp_path / "models").mkdir()
    with pytest.raises(FileNotFoundError):
        m.path_of("nope.gguf")
    (tmp_path / "models" / "a.gguf").write_bytes(b"1")
    assert m.path_of("a.gguf").name == "a.gguf"


def test_delete_removes_file_only(tmp_path):
    m = lm(tmp_path)
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "a.gguf").write_bytes(b"1")
    (tmp_path / "keep.gguf").write_bytes(b"1")
    m.delete("a.gguf")
    assert m.list() == [] and (tmp_path / "keep.gguf").exists()
    with pytest.raises(ValueError):
        m.delete("../keep.gguf")


# ------------------------------------------------------------ Hugging Face download
TREE = [{"type": "file", "path": "m-Q4_K_M.gguf", "size": len(GGUF), "lfs": {"oid": SHA, "size": len(GGUF)}},
        {"type": "file", "path": "m-Q8_0.gguf", "size": 999, "lfs": {"oid": "f" * 64, "size": 999}}]


def hf_world(hits=None):
    hits = hits if hits is not None else []

    def h(req):
        if req.url.host == "huggingface.co" and "/api/models/" in req.url.path:
            return httpx.Response(200, json=TREE)
        if req.url.host == "huggingface.co" and "/resolve/main/" in req.url.path:
            hits.append(req.url.path)
            return httpx.Response(200, content=GGUF)
        return httpx.Response(404)
    return httpx.AsyncClient(transport=httpx.MockTransport(h), follow_redirects=True), hits


async def test_hf_files_now_exposes_the_published_sha256():
    c, _ = hf_world()
    f = await hf_files("u/m-GGUF", c)
    assert f[0]["sha256"] == "f" * 64 or f[0]["sha256"] == SHA
    assert {x["quant"]: x["sha256"] for x in f}["Q4_K_M"] == SHA


async def test_download_hf_verifies_sha_and_saves_under_models(tmp_path):
    c, hits = hf_world()
    m = lm(tmp_path, client=c)
    ev = await collect(m.download_hf("hf.co/u/m-GGUF:Q4_K_M"))
    assert ev[-1]["status"] == "success"
    assert (tmp_path / "models" / "m-Q4_K_M.gguf").read_bytes() == GGUF
    assert hits == ["/u/m-GGUF/resolve/main/m-Q4_K_M.gguf"]


async def test_download_hf_is_case_insensitive_on_quant_and_skips_existing(tmp_path):
    c, hits = hf_world()
    m = lm(tmp_path, client=c)
    await collect(m.download_hf("hf.co/u/m-GGUF:q4_k_m"))
    n = len(hits)
    await collect(m.download_hf("hf.co/u/m-GGUF:Q4_K_M"))
    assert len(hits) == n


async def test_download_hf_wrong_checksum_is_rejected_and_deleted(tmp_path, monkeypatch):
    c, _ = hf_world()
    bad = [{**TREE[0], "lfs": {"oid": "0" * 64, "size": len(GGUF)}}]
    c2 = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=bad) if "/api/models/" in r.url.path else httpx.Response(200, content=GGUF)), follow_redirects=True)
    with pytest.raises(DownloadError, match="checksum"):
        await collect(lm(tmp_path, client=c2).download_hf("hf.co/u/m-GGUF:Q4_K_M"))
    assert lm(tmp_path).list() == []


async def test_download_hf_unknown_quant_and_bad_tags(tmp_path):
    c, _ = hf_world()
    m = lm(tmp_path, client=c)
    with pytest.raises(LookupError, match="Q2_K"):
        await collect(m.download_hf("hf.co/u/m-GGUF:Q2_K"))
    for bad in ["u/m-GGUF:Q4_K_M", "hf.co/u:Q4_K_M", "hf.co/../etc:Q4_K_M", "hf.co/u/m-GGUF"]:
        with pytest.raises((ValueError, CatalogError)):
            await collect(m.download_hf(bad))


# -------------------------------------------------------------- import from Ollama
def make_ollama(tmp_path, blob=GGUF):
    root = tmp_path / "ollama"
    (root / "blobs").mkdir(parents=True)
    digest = "sha256:" + hashlib.sha256(blob).hexdigest()
    (root / "blobs" / digest.replace(":", "-")).write_bytes(blob)
    man = root / "manifests" / "registry.ollama.ai" / "library" / "qwen3" / "4b-instruct"
    man.parent.mkdir(parents=True)
    man.write_text(json.dumps({"layers": [
        {"mediaType": "application/vnd.ollama.image.model", "digest": digest, "size": len(blob)},
        {"mediaType": "application/vnd.ollama.image.template", "digest": "sha256:" + "1" * 64, "size": 10}]}))
    # a manifest whose blob is missing, and one without any model layer -> both ignored
    ghost = root / "manifests" / "registry.ollama.ai" / "library" / "ghost" / "latest"
    ghost.parent.mkdir(parents=True)
    ghost.write_text(json.dumps({"layers": [{"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:" + "2" * 64, "size": 5}]}))
    nolayer = root / "manifests" / "registry.ollama.ai" / "library" / "empty" / "latest"
    nolayer.parent.mkdir(parents=True)
    nolayer.write_text(json.dumps({"layers": []}))
    return root


def test_ollama_models_are_discovered(tmp_path):
    m = lm(tmp_path, ollama=make_ollama(tmp_path))
    rows = m.ollama_models()
    assert [(r["name"], r["size_bytes"]) for r in rows] == [("qwen3:4b-instruct", len(GGUF))]


def test_ollama_models_when_ollama_dir_missing(tmp_path):
    assert lm(tmp_path, ollama=tmp_path / "nowhere").ollama_models() == []


async def test_import_links_the_blob_without_copying_and_lists_it(tmp_path):
    m = lm(tmp_path, ollama=make_ollama(tmp_path))
    ev = await collect(m.import_ollama("qwen3:4b-instruct"))
    assert ev[-1]["status"] == "success"
    dest = tmp_path / "models" / "qwen3-4b-instruct.gguf"
    assert dest.read_bytes() == GGUF
    assert [r["name"] for r in m.list()] == ["qwen3-4b-instruct.gguf"]


async def test_import_is_idempotent(tmp_path):
    m = lm(tmp_path, ollama=make_ollama(tmp_path))
    await collect(m.import_ollama("qwen3:4b-instruct"))
    ev = await collect(m.import_ollama("qwen3:4b-instruct"))
    assert ev[-1]["status"] == "success" and len(m.list()) == 1


async def test_import_falls_back_to_copy_with_progress_when_link_fails(tmp_path, monkeypatch):
    m = lm(tmp_path, ollama=make_ollama(tmp_path))

    def nope(*a, **k):
        raise OSError("cross-device link")
    monkeypatch.setattr(os, "link", nope)
    ev = await collect(m.import_ollama("qwen3:4b-instruct", chunk=4096))
    assert [e["completed"] for e in ev if "completed" in e][-1] == len(GGUF)
    assert (tmp_path / "models" / "qwen3-4b-instruct.gguf").read_bytes() == GGUF
    assert ev[-1]["status"] == "success"


async def test_import_unknown_or_unsafe_model(tmp_path):
    m = lm(tmp_path, ollama=make_ollama(tmp_path))
    with pytest.raises(LookupError):
        await collect(m.import_ollama("nope:1b"))
    with pytest.raises(LookupError):
        await collect(m.import_ollama("ghost:latest"))     # blob missing on disk
    with pytest.raises(ValueError):
        await collect(m.import_ollama("../../etc/passwd"))
