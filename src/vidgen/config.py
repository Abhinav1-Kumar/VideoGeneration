"""Runtime settings. Every value can be set in `config.txt` (KEY=VALUE lines, in the folder you run from) or by
an environment variable with the VIDGEN_ prefix (e.g. VIDGEN_LLM_BACKEND=anthropic); environment variables win."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

CONFIG_FILE = "config.txt"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIDGEN_", env_file=CONFIG_FILE, extra="ignore",
                                      populate_by_name=True)

    # Storage
    database_url: str = "sqlite:///var/vidgen.db"
    media_root: Path = Path("var/media")
    auto_create_schema: bool = True  # dev/test convenience; use Alembic migrations for Postgres

    # LLM agents
    llm_backend: Literal["mock", "anthropic"] = "mock"
    llm_model: str = "claude-opus-5-5"
    llm_max_tokens: int = 16000
    # None: the SDK finds credentials itself (ANTHROPIC_API_KEY in the environment, or `ant auth login`)
    anthropic_api_key: str | None = Field(None, validation_alias=AliasChoices("ANTHROPIC_API_KEY",
                                                                              "VIDGEN_ANTHROPIC_API_KEY"))

    # Image / video generation
    provider_backend: Literal["mock", "fal"] = "mock"
    fal_api_key: str | None = Field(None, validation_alias=AliasChoices("FAL_KEY", "VIDGEN_FAL_API_KEY"))
    default_image_model: str = "nano-banana-pro"
    default_video_model: str = "veo-3.1"
    mock_provider_latency_s: float = 0.0
    mock_provider_failure_rate: float = 0.0
    provider_poll_interval_s: float = 2.0
    provider_timeout_s: float = 900.0
    max_generation_attempts: int = 2
    max_parallel_generations: int = 4

    # Orchestration
    worker_poll_interval_s: float = 1.0

    # Logging: the console shows one line per step; the file also gets, at DEBUG, the full JSON every agent and
    # judge receives (system prompt + input) and returns, every generation request, and HTTP request bodies.
    log_level: str = "DEBUG"  # level of the log file
    log_file: Path | None = Path("var/logs/vidgen.log")

    # Web host
    session_secret: str = "dev-insecure-change-me"
    web_plugins: list[str] = ["vidgen_chat.web:plugin"]
