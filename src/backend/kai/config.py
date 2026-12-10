import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

from .paths import app_home, resource_root, state_dir  # noqa: E402

ROOT = resource_root()

class ConfigError(Exception):
    pass

@dataclass(frozen=True)
class Config:
    google_api_key: str = field(default="", repr=False)
    ollama_host: str = "http://localhost:11434"
    local_model: str = "qwen3:4b-instruct"
    embed_model: str = "nomic-embed-text"
    claude_bin: str = "claude"
    gemini_bin: str = "gemini"
    coder_backend: str = "claude"
    claude_model: str = "claude-sonnet-5"
    claude_effort: str = "low"
    telegram_token: str = field(default="", repr=False)
    allowed_senders: frozenset = frozenset({"cli:me"})
    home: Path = ROOT

    @property
    def state(self) -> Path:
        return state_dir(self.home)

    @property
    def workspace(self) -> Path:
        return self.state / "workspace"

    def require(self, name: str):
        v = getattr(self, name)
        if not v:
            raise ConfigError(f"missing required config: {name}")
        return v

def load_config(env_file=None, environ=None) -> Config:
    env_file = Path(env_file) if env_file else app_home() / ".env"
    vals = dict(dotenv_values(env_file)) if env_file.exists() else {}
    vals.update(os.environ if environ is None else environ)
    g = lambda k, d="": vals.get(k) or d
    return Config(
        google_api_key=g("GOOGLE_API_KEY"),
        ollama_host=g("OLLAMA_HOST", Config.ollama_host).rstrip("/"),
        local_model=g("LOCAL_MODEL", Config.local_model),
        embed_model=g("EMBED_MODEL", Config.embed_model),
        claude_bin=g("CLAUDE_BIN", "claude"),
        gemini_bin=g("GEMINI_BIN", "gemini"),
        coder_backend=g("CODER_BACKEND", "claude"),
        claude_model=g("CLAUDE_MODEL", "claude-sonnet-5"),
        claude_effort=g("CLAUDE_EFFORT", "low"),
        telegram_token=g("TELEGRAM_BOT_TOKEN"),
        allowed_senders=frozenset(x.strip() for x in g("ALLOWED_SENDERS", "cli:me").split(",") if x.strip()),
        home=Path(g("KAI_HOME", str(ROOT))),
    )
