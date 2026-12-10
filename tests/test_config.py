import pytest

from kai.config import ConfigError, load_config


def test_defaults_and_env(tmp_path):
    f = tmp_path / ".env"; f.write_text("GOOGLE_API_KEY=abc\nLOCAL_MODEL=x\n", encoding="utf-8")
    c = load_config(f, environ={})
    assert c.google_api_key == "abc" and c.local_model == "x"
    assert c.ollama_host == "http://localhost:11434"

def test_environ_overrides_file(tmp_path):
    f = tmp_path / ".env"; f.write_text("LOCAL_MODEL=x\n", encoding="utf-8")
    assert load_config(f, environ={"LOCAL_MODEL": "y"}).local_model == "y"

def test_missing_file_ok_key_empty(tmp_path):
    assert load_config(tmp_path / "none", environ={}).google_api_key == ""

def test_require(tmp_path):
    c = load_config(tmp_path / "none", environ={})
    with pytest.raises(ConfigError):
        c.require("google_api_key")

def test_repr_hides_key(tmp_path):
    f = tmp_path / ".env"; f.write_text("GOOGLE_API_KEY=SECRET123\n", encoding="utf-8")
    assert "SECRET123" not in repr(load_config(f, environ={}))
