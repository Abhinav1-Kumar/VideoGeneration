"""Composition root of the core: builds every service from Settings.

Interfaces call `build_core()` once. Evals call it with `overrides` to swap the LLM, providers or
agent prompts without touching pipeline code.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from sqlalchemy import Engine

from vidgen.agents import AgentRunner, Agents
from vidgen.config import Settings
from vidgen.domain import Base
from vidgen.infra.db import make_engine, make_session_factory
from vidgen.llm import LLMClient, make_llm_client
from vidgen.media import LocalMediaStore, MediaService
from vidgen.pipeline import PipelineConfig, PipelineDeps, PipelineRunner, Worker
from vidgen.providers import MockProvider, Provider, ProviderRegistry

from .service import CoreService

log = logging.getLogger(__name__)


@dataclass
class CoreOverrides:
    """Replace parts of the core (tests, evals). Anything left None comes from Settings."""

    llm: LLMClient | None = None
    providers: list[Provider] | None = None
    prompt_overrides: dict[str, str] = field(default_factory=dict)


@dataclass
class Core:
    settings: Settings
    service: CoreService
    engine: Engine
    _worker: Worker

    async def run_pending(self) -> int:
        """Advance every queued run until it reaches a review, finishes or fails (used by the CLI and tests)."""
        return await self._worker.run_until_idle()

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Background worker loop (used by the web host)."""
        self._worker.recover_stale()
        await self._worker.run_forever(stop)

    def close(self) -> None:
        self.engine.dispose()


def build_core(settings: Settings | None = None, overrides: CoreOverrides | None = None) -> Core:
    settings = settings or Settings()
    overrides = overrides or CoreOverrides()

    engine = make_engine(settings.database_url)
    if settings.auto_create_schema:
        Base.metadata.create_all(engine)
    session_factory = make_session_factory(engine)

    store = LocalMediaStore(settings.media_root)
    media = MediaService(store)

    registry = ProviderRegistry()
    for provider in overrides.providers or _default_providers(settings, store):
        registry.register(provider)
    for model_id in (settings.default_image_model, settings.default_video_model):
        registry.capabilities(model_id)  # fail fast on a misconfigured default

    llm = overrides.llm or make_llm_client(settings.llm_backend, settings.llm_model, settings.llm_max_tokens,
                                         settings.anthropic_api_key)
    agents = Agents()
    agent_runner = AgentRunner(llm, prompt_overrides=overrides.prompt_overrides)

    mock_only = settings.provider_backend == "mock" and overrides.providers is None
    config = PipelineConfig(
        default_image_model=settings.default_image_model,
        default_video_model=settings.default_video_model,
        poll_interval_s=min(settings.provider_poll_interval_s, 0.2) if mock_only else settings.provider_poll_interval_s,
        provider_timeout_s=settings.provider_timeout_s,
        max_generation_attempts=settings.max_generation_attempts,
        max_parallel_generations=settings.max_parallel_generations,
    )
    deps = PipelineDeps(session_factory=session_factory, registry=registry, agents=agents,
                        agent_runner=agent_runner, media=media, config=config)
    worker = Worker(PipelineRunner(deps), poll_interval_s=settings.worker_poll_interval_s)
    service = CoreService(session_factory, registry, media, config, agents, agent_runner)
    return Core(settings=settings, service=service, engine=engine, _worker=worker)


def _default_providers(settings: Settings, store: LocalMediaStore) -> list[Provider]:
    if settings.provider_backend == "mock":
        return [MockProvider(store.root / "_provider_mock", latency_s=settings.mock_provider_latency_s,
                             failure_rate=settings.mock_provider_failure_rate)]
    if settings.provider_backend == "fal":
        from vidgen.providers.adapters.fal import FalProvider

        if not settings.fal_api_key:
            raise ValueError("FAL_KEY is required for VIDGEN_PROVIDER_BACKEND=fal (set it in config.txt)")
        return [FalProvider(settings.fal_api_key)]
    raise ValueError(f"unknown provider backend {settings.provider_backend!r}")

