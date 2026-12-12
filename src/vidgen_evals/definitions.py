"""Suites (what to generate) and configurations (how), loaded from JSON files.

A suite is a list of cases. A case is a brief with a target length, optionally with fixed render settings
or a style guide.

A configuration is the system under test: core settings (models, ...), render settings applied to every
case, and prompt overrides per agent. Bundled ones live next to this file; any path works too.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

HERE = Path(__file__).parent
SUITES_DIR = HERE / "suites"
CONFIGS_DIR = HERE / "configs"

# Settings an eval configuration may change. Storage, auth and plugin settings belong to the eval runner.
TUNABLE_SETTINGS = {
    "llm_backend", "llm_model", "llm_max_tokens", "provider_backend", "default_image_model", "default_video_model",
    "mock_provider_latency_s", "mock_provider_failure_rate", "max_generation_attempts", "max_parallel_generations",
}


class Case(BaseModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    brief: str
    target_duration_s: float = 24.0
    render_settings: dict[str, Any] = {}
    style_guide: dict[str, Any] = {}
    tags: list[str] = []


class Suite(BaseModel):
    name: str
    description: str = ""
    cases: list[Case] = Field(min_length=1)

    @field_validator("cases")
    @classmethod
    def _unique(cls, cases: list[Case]) -> list[Case]:
        ids = [c.id for c in cases]
        if len(ids) != len(set(ids)):
            raise ValueError("case ids must be unique")
        return cases

    def checksum(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class EvalConfig(BaseModel):
    name: str
    description: str = ""
    settings: dict[str, Any] = {}  # Settings overrides, see TUNABLE_SETTINGS
    render: dict[str, Any] = {}  # RenderSettings overrides applied to every case (e.g. video_model)
    prompts: dict[str, str] = {}  # agent name → prompt text (file paths are resolved when loading)

    @field_validator("settings")
    @classmethod
    def _tunable(cls, settings: dict[str, Any]) -> dict[str, Any]:
        bad = sorted(set(settings) - TUNABLE_SETTINGS)
        if bad:
            raise ValueError(f"these settings cannot be changed by an eval config: {bad}")
        return settings

    def with_overrides(self, assignments: list[str]) -> EvalConfig:
        """Apply `key=value` strings (e.g. from the command line) to settings or render (`render.video_model=x`)."""
        settings, render = dict(self.settings), dict(self.render)
        for item in assignments:
            key, _, raw = item.partition("=")
            if not key or not _:
                raise ValueError(f"expected key=value, got {item!r}")
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                value = raw
            if key.startswith("render."):
                render[key.removeprefix("render.")] = value
            else:
                settings[key] = value
        suffix = ",".join(assignments)
        return EvalConfig(name=f"{self.name}+{suffix}" if assignments else self.name, description=self.description,
                          settings=settings, render=render, prompts=self.prompts)


def _resolve(name_or_path: str, folder: Path) -> Path:
    path = Path(name_or_path)
    if path.suffix == ".json" and path.exists():
        return path
    bundled = folder / f"{name_or_path}.json"
    if bundled.exists():
        return bundled
    choices = ", ".join(sorted(p.stem for p in folder.glob("*.json")))
    raise FileNotFoundError(f"no such file or bundled name: {name_or_path!r} (bundled: {choices})")


def load_suite(name_or_path: str) -> Suite:
    return Suite.model_validate(json.loads(_resolve(name_or_path, SUITES_DIR).read_text()))


def load_config(name_or_path: str = "baseline") -> EvalConfig:
    path = _resolve(name_or_path, CONFIGS_DIR)
    data = json.loads(path.read_text())
    prompts = {}
    for agent, value in (data.get("prompts") or {}).items():
        file = (path.parent / value) if not Path(value).is_absolute() else Path(value)
        prompts[agent] = file.read_text() if value.endswith(".md") and file.exists() else value
    data["prompts"] = prompts
    return EvalConfig.model_validate(data)


def bundled_suites() -> list[Suite]:
    return [load_suite(p.stem) for p in sorted(SUITES_DIR.glob("*.json"))]


def bundled_configs() -> list[EvalConfig]:
    return [load_config(p.stem) for p in sorted(CONFIGS_DIR.glob("*.json"))]
