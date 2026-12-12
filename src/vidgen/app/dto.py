"""Objects returned by CoreService. Interfaces depend on these, never on ORM entities."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from vidgen.domain import RenderSettings, StyleGuide

__all__ = [
    "RenderSettings", "StyleGuide", "UserDTO", "ProjectDTO", "ModelDTO", "MediaDTO", "RunDTO", "ScreenplaySummary",
    "VideoDTO", "DesignDTO", "CastDTO", "ShotDTO", "KeyframeDTO", "ScreenplayDTO", "EventDTO", "AgentRunDTO",
    "GenerationDTO", "PromptDTO", "RunReport", "ShotDiff", "DesignDiff", "ScreenplayDiff",
]


class _DTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserDTO(_DTO):
    id: uuid.UUID
    email: str
    display_name: str


class ProjectDTO(_DTO):
    id: uuid.UUID
    name: str
    render_settings: RenderSettings
    style_guide: StyleGuide
    auto_approve: bool
    created_at: datetime


class ModelDTO(BaseModel):
    model_id: str
    vendor: str
    kind: str
    display_name: str
    resolutions: list[str]
    aspect_ratios: list[str]
    durations_s: list[float]
    supports_end_frame: bool
    native_audio: bool
    max_reference_images: int
    cost_per_second: float | None
    cost_per_image: float | None
    notes: str


class MediaDTO(_DTO):
    id: uuid.UUID
    mime_type: str
    width: int | None = None
    height: int | None = None
    duration_s: float | None = None
    has_audio: bool = False


class RunDTO(_DTO):
    id: uuid.UUID
    project_id: uuid.UUID
    video_id: uuid.UUID
    screenplay_id: uuid.UUID
    status: str
    current_stage: str
    est_cost: float | None
    actual_cost: float
    error: str | None
    client_ref: str | None
    created_at: datetime


# ----------------------------------------------------------------------------- the screenplay


class ScreenplaySummary(BaseModel):
    id: uuid.UUID
    video_id: uuid.UUID
    version: int
    parent_id: uuid.UUID | None  # None: the first request; else the version this change was made on
    request: str  # the user's words (the brief)
    status: str
    review: Literal["screenplay", "designs", "keyframes", "final"] | None  # the review open on it, if any
    title: str
    logline: str
    media_id: uuid.UUID | None  # the final video
    created_at: datetime
    run: RunDTO | None = None


class VideoDTO(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    title: str
    target_duration_s: float
    current_screenplay_id: uuid.UUID | None  # the finished version shown
    latest: ScreenplaySummary | None = None
    created_at: datetime


class DesignDTO(BaseModel):
    """A character, prop or location."""

    id: uuid.UUID
    kind: Literal["character", "prop", "location"]
    key: str
    name: str
    description: str
    attributes: dict[str, Any]
    image_prompt: str | None
    image: MediaDTO | None


class CastDTO(BaseModel):
    """A character, prop or location as it appears in one shot."""

    key: str
    name: str
    note: str = ""


class ShotDTO(BaseModel):
    id: uuid.UUID
    position: int  # starts at keyframe `position`, ends at keyframe `position + 1`
    label: str
    description: str
    camera: str
    lighting: str
    duration_s: float
    transition_out: str
    location: CastDTO | None
    characters: list[CastDTO]
    props: list[CastDTO]
    motion_prompt: str | None
    clip: MediaDTO | None


class KeyframeDTO(BaseModel):
    id: uuid.UUID
    position: int
    description: str
    prompt: str
    element_keys: list[str]
    image: MediaDTO | None


class ScreenplayDTO(ScreenplaySummary):
    synopsis: str
    render_settings: RenderSettings
    total_duration_s: float
    change_plan: dict[str, Any] | None  # changes only: the Screenplay Editor's plan and the work it leaves
    characters: list[DesignDTO]
    props: list[DesignDTO]
    locations: list[DesignDTO]
    shots: list[ShotDTO]
    keyframes: list[KeyframeDTO]  # N+1 for N shots
    timeline: list[dict[str, Any]]
    media: MediaDTO | None


class ShotDiff(BaseModel):
    position: int
    change: Literal["unchanged", "changed", "added", "removed"]
    changed: list[str] = []  # text | duration | cast | clip
    before: ShotDTO | None = None
    after: ShotDTO | None = None


class DesignDiff(BaseModel):
    kind: str
    key: str
    name: str
    change: Literal["changed", "added", "removed"]
    before_description: str | None
    after_description: str | None


class ScreenplayDiff(BaseModel):
    base_id: uuid.UUID
    other_id: uuid.UUID
    base_version: int
    other_version: int
    shots: list[ShotDiff]
    designs: list[DesignDiff]  # only characters, props and locations that differ
    reused_shots: int
    changed_shots: int


# ----------------------------------------------------------------------------- runs and logs


class EventDTO(_DTO):
    id: int
    type: str
    project_id: uuid.UUID
    video_id: uuid.UUID | None
    pipeline_run_id: uuid.UUID | None
    client_ref: str | None
    payload: dict[str, Any]
    created_at: datetime


class AgentRunDTO(_DTO):
    id: uuid.UUID
    agent: str
    model: str
    prompt_checksum: str
    input: dict[str, Any]  # {"input": the agent's input JSON, "attempt": 1|2, "previous_error": ...}
    output: dict[str, Any] | None  # the agent's output JSON
    input_tokens: int
    output_tokens: int
    cost: float
    latency_ms: int
    error: str | None
    created_at: datetime


class GenerationDTO(_DTO):
    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    kind: str
    provider: str
    model_id: str
    status: str
    prompt: str
    params: dict[str, Any] = {}
    input_media_ids: list[str] = []  # reference images / start and end frames given to the model
    cost: float | None
    latency_ms: int
    attempts: int
    error: str | None
    output_media_id: uuid.UUID | None
    created_at: datetime


class PromptDTO(BaseModel):
    agent: str
    checksum: str  # sha256 of the body: identifies a prompt across databases (e.g. eval workspaces)
    body: str


class RunReport(BaseModel):
    run: RunDTO
    agent_runs: list[AgentRunDTO]
    generations: list[GenerationDTO]
    llm_cost: float
    generation_cost: float
    total_cost: float
