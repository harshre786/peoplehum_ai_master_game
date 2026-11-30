"""All configuration comes from environment variables with safe defaults (NFR-6)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Minimal .env loader so `make run` picks up a local .env without extra dependencies."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _flag(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _path(name: str, default: str) -> Path:
    p = Path(os.getenv(name, default))
    return p if p.is_absolute() else ROOT / p


@dataclass(frozen=True)
class Settings:
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "http://localhost:11434/v1").rstrip("/"))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "llama3.2:3b"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", "none"))
    llm_timeout_s: float = field(default_factory=lambda: float(os.getenv("LLM_TIMEOUT_S", "25")))
    llm_json_mode: bool = field(default_factory=lambda: _flag("LLM_JSON_MODE", "1"))
    llm_disable_thinking: bool = field(default_factory=lambda: _flag("LLM_DISABLE_THINKING", "1"))
    llm_reasoning_effort: str = field(default_factory=lambda: os.getenv("LLM_REASONING_EFFORT", "none").strip())
    mock_llm: bool = field(default_factory=lambda: _flag("MOCK_LLM", "0"))
    fast_path: bool = field(default_factory=lambda: _flag("FAST_PATH", "1"))
    llm_narration: bool = field(default_factory=lambda: _flag("LLM_NARRATION", "1"))
    world_path: Path = field(default_factory=lambda: _path("WORLD_PATH", "world.yaml"))
    mechanics_path: Path = field(default_factory=lambda: _path("MECHANICS_PATH", "mechanics.yaml"))
    db_path: Path = field(default_factory=lambda: _path("DB_PATH", "data/game.db"))
    log_path: Path = field(default_factory=lambda: _path("LOG_PATH", "logs/turns.jsonl"))
    host: str = field(default_factory=lambda: os.getenv("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("PORT", "8000")))


def get_settings() -> Settings:
    return Settings()
