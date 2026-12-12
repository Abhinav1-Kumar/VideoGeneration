from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from vidgen.agents import AgentRunner, Agents
from vidgen.domain import (
    DESIGN_TABLES,
    Keyframe,
    PipelineRun,
    Project,
    RenderSettings,
    Screenplay,
    Shot,
    Stage,
    StyleGuide,
    Video,
)
from vidgen.events import publish
from vidgen.media import MediaService
from vidgen.providers import ModelCapabilities, ProviderRegistry


@dataclass(frozen=True)
class PipelineConfig:
    default_image_model: str
    default_video_model: str
    poll_interval_s: float = 2.0
    provider_timeout_s: float = 900.0
    max_generation_attempts: int = 2
    max_parallel_generations: int = 4


@dataclass
class PipelineDeps:
    """Long-lived services shared by every stage."""

    session_factory: sessionmaker[Session]
    registry: ProviderRegistry
    agents: Agents
    agent_runner: AgentRunner
    media: MediaService
    config: PipelineConfig


@dataclass
class StageContext:
    deps: PipelineDeps
    session: Session
    run: PipelineRun
    project: Project
    video: Video
    screenplay: Screenplay
    stage: Stage

    @property
    def render(self) -> RenderSettings:
        return RenderSettings.model_validate(self.screenplay.render_settings)

    @property
    def style(self) -> StyleGuide:
        return StyleGuide.model_validate(self.project.style_guide or {})

    @property
    def feedback(self) -> str | None:
        return (self.run.feedback or {}).get(self.stage.value)

    @property
    def image_model(self) -> ModelCapabilities:
        return self.deps.registry.capabilities(self.render.image_model or self.deps.config.default_image_model)

    @property
    def video_model(self) -> ModelCapabilities:
        return self.deps.registry.capabilities(self.render.video_model or self.deps.config.default_video_model)

    def publish(self, type: str, payload: dict[str, Any] | None = None) -> None:
        publish(self.session, type, project_id=self.project.id, video_id=self.video.id, run=self.run,
                payload={"screenplay_id": self.screenplay.id, "stage": self.stage.value, **(payload or {})})

    def commit(self) -> None:
        self.session.commit()

    def shots(self) -> list[Shot]:
        return list(self.session.scalars(select(Shot).where(Shot.screenplay_id == self.screenplay.id)
                                         .order_by(Shot.position)))

    def keyframes(self) -> list[Keyframe]:
        return list(self.session.scalars(select(Keyframe).where(Keyframe.screenplay_id == self.screenplay.id)
                                         .order_by(Keyframe.position)))

    def designs(self) -> list[tuple[str, Any]]:
        """(kind, row) for every character, prop and location, in that order."""
        out = []
        for kind, table in DESIGN_TABLES.items():
            out += [(kind, row) for row in self.session.scalars(
                select(table).where(table.screenplay_id == self.screenplay.id).order_by(table.created_at, table.key))]
        return out
