"""Eval settings (env prefix VIDGEN_EVAL_). The eval tables live in the main database unless overridden."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

from vidgen.config import CONFIG_FILE, Settings


class EvalSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VIDGEN_EVAL_", env_file=CONFIG_FILE, extra="ignore")

    database_url: str | None = None  # eval tables; default: the core's database_url
    workspace_root: Path = Path("var/evals")  # one sub-folder (core db + media) per eval run
    judge_backend: Literal["mock", "anthropic"] | None = None  # default: the core's llm_backend
    judge_model: str = "claude-opus-5-5"
    judges: list[str] = ["screenplay", "shot", "keyframe", "character", "prop", "location"]  # see judges/
    judge_concurrency: int = 4  # parallel judge calls per video

    def eval_database_url(self, core: Settings) -> str:
        return self.database_url or core.database_url

    def resolved_judge_backend(self, core: Settings) -> str:
        return self.judge_backend or core.llm_backend
