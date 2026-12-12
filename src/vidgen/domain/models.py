"""The core tables. See docs/FINAL_STATE.md, section 2.

A screenplay row is one version of a video. Its shots, characters, props, locations and keyframes belong to
that version; a change copies them into a new version (`parent_id` = the row it came from), keeping the
image and clip ids of everything it does not change.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, IdMixin, TimestampMixin, enum_column, utcnow
from .enums import (
    GenerationKind,
    GenerationStatus,
    ProjectStatus,
    RunStatus,
    ScreenplayStatus,
    Stage,
    Transition,
    UserStatus,
)

# ----------------------------------------------------------------------------- users and projects


class User(IdMixin, TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("auth_provider", "auth_subject"),)

    auth_provider: Mapped[str] = mapped_column(String(40))
    auth_subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str] = mapped_column(String(320), unique=True)
    display_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[UserStatus] = enum_column(UserStatus, default=UserStatus.ACTIVE)
    last_login_at: Mapped[datetime | None]


class Project(IdMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    owner_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    render_settings: Mapped[dict[str, Any]] = mapped_column(default=dict)
    style_guide: Mapped[dict[str, Any]] = mapped_column(default=dict)
    auto_approve: Mapped[bool] = mapped_column(default=False)  # every review passes automatically
    status: Mapped[ProjectStatus] = enum_column(ProjectStatus, default=ProjectStatus.ACTIVE)


class Video(IdMixin, TimestampMixin, Base):
    __tablename__ = "videos"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(300))
    target_duration_s: Mapped[float]
    current_screenplay_id: Mapped[uuid.UUID | None]  # the finished version shown (no FK: avoids a cycle)


class Brief(IdMixin, TimestampMixin, Base):
    """What the user entered: the first request, or a change request. Nothing else."""

    __tablename__ = "briefs"

    video_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("videos.id"), index=True)
    text: Mapped[str] = mapped_column(Text)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


# ----------------------------------------------------------------------------- the screenplay


class Screenplay(IdMixin, TimestampMixin, Base):
    """One version of a video: the source of truth for everything generated from it."""

    __tablename__ = "screenplays"
    __table_args__ = (UniqueConstraint("video_id", "version"),)

    video_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("videos.id"), index=True)
    version: Mapped[int]
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("screenplays.id"))
    brief_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("briefs.id"))
    title: Mapped[str] = mapped_column(String(300), default="")
    logline: Mapped[str] = mapped_column(Text, default="")
    synopsis: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[ScreenplayStatus] = enum_column(ScreenplayStatus, default=ScreenplayStatus.WRITING)
    render_settings: Mapped[dict[str, Any]] = mapped_column(default=dict)  # snapshot, incl. model ids
    change_plan: Mapped[dict[str, Any] | None]  # changes only: the Screenplay Editor's plan + estimated cost
    final_media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media_files.id"))
    timeline: Mapped[list[Any]] = mapped_column(default=list)  # [{position, shot_id, start_s, end_s}]


class _Design:
    """Fields shared by characters, props and locations."""

    screenplay_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screenplays.id"), index=True)
    key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    attributes: Mapped[dict[str, Any]] = mapped_column(default=dict)
    image_prompt: Mapped[str | None] = mapped_column(Text)
    image_media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media_files.id"))


class Character(IdMixin, TimestampMixin, _Design, Base):
    __tablename__ = "characters"
    __table_args__ = (UniqueConstraint("screenplay_id", "key"),)

    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("characters.id"))


class Prop(IdMixin, TimestampMixin, _Design, Base):
    __tablename__ = "props"
    __table_args__ = (UniqueConstraint("screenplay_id", "key"),)

    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("props.id"))


class Location(IdMixin, TimestampMixin, _Design, Base):
    __tablename__ = "locations"
    __table_args__ = (UniqueConstraint("screenplay_id", "key"),)

    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("locations.id"))


class Shot(IdMixin, TimestampMixin, Base):
    """A shot starts at keyframe `position` and ends at keyframe `position + 1`."""

    __tablename__ = "shots"
    __table_args__ = (UniqueConstraint("screenplay_id", "position"),)

    screenplay_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screenplays.id"), index=True)
    position: Mapped[int]
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("shots.id"))
    label: Mapped[str] = mapped_column(String(300), default="")
    description: Mapped[str] = mapped_column(Text)  # what happens
    camera: Mapped[str] = mapped_column(Text, default="")  # framing, angle, movement
    lighting: Mapped[str] = mapped_column(Text, default="")  # light, time of day, mood
    duration_s: Mapped[float]
    transition_out: Mapped[Transition] = enum_column(Transition, default=Transition.CUT)
    location_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("locations.id"))
    motion_prompt: Mapped[str | None] = mapped_column(Text)
    clip_media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media_files.id"))


class ShotCharacter(IdMixin, Base):
    __tablename__ = "shot_characters"
    __table_args__ = (UniqueConstraint("shot_id", "character_id"),)

    shot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shots.id"), index=True)
    character_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("characters.id"), index=True)
    note: Mapped[str] = mapped_column(Text, default="")  # what the character does in this shot


class ShotProp(IdMixin, Base):
    __tablename__ = "shot_props"
    __table_args__ = (UniqueConstraint("shot_id", "prop_id"),)

    shot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("shots.id"), index=True)
    prop_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("props.id"), index=True)
    note: Mapped[str] = mapped_column(Text, default="")  # how the prop is used in this shot


class Keyframe(IdMixin, TimestampMixin, Base):
    """Frame `position` ends shot position-1 and starts shot position (N shots → N+1 frames)."""

    __tablename__ = "keyframes"
    __table_args__ = (UniqueConstraint("screenplay_id", "position"),)

    screenplay_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screenplays.id"), index=True)
    position: Mapped[int]
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("keyframes.id"))
    description: Mapped[str] = mapped_column(Text, default="")  # empty = not planned yet
    prompt: Mapped[str] = mapped_column(Text, default="")
    element_keys: Mapped[list[Any]] = mapped_column(default=list)  # characters, props, location visible in it
    image_media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media_files.id"))


# ----------------------------------------------------------------------------- runs and logs


class PipelineRun(IdMixin, TimestampMixin, Base):
    """Produces one screenplay version, from the screenplay stage to the final review."""

    __tablename__ = "pipeline_runs"
    __table_args__ = (Index("ix_pipeline_runs_status", "status"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    video_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("videos.id"), index=True)
    screenplay_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("screenplays.id"), index=True)
    client_ref: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[RunStatus] = enum_column(RunStatus, default=RunStatus.QUEUED)
    current_stage: Mapped[Stage] = enum_column(Stage, default=Stage.SCREENPLAY)
    feedback: Mapped[dict[str, Any]] = mapped_column(default=dict)  # {stage: comment} from "request changes"
    est_cost: Mapped[float | None]
    actual_cost: Mapped[float] = mapped_column(default=0.0)
    error: Mapped[str | None] = mapped_column(Text)
    started_by_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    finished_at: Mapped[datetime | None]


class AgentRun(IdMixin, TimestampMixin, Base):
    __tablename__ = "agent_runs"

    pipeline_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    agent: Mapped[str] = mapped_column(String(60))
    prompt_checksum: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    input: Mapped[dict[str, Any]] = mapped_column(default=dict)
    output: Mapped[dict[str, Any] | None]
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost: Mapped[float] = mapped_column(default=0.0)
    latency_ms: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)


class Generation(IdMixin, TimestampMixin, Base):
    """One image or video model call. `subject_type`: character | prop | location | keyframe | shot."""

    __tablename__ = "generations"

    pipeline_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pipeline_runs.id"), index=True)
    subject_type: Mapped[str] = mapped_column(String(20))
    subject_id: Mapped[uuid.UUID]
    kind: Mapped[GenerationKind] = enum_column(GenerationKind)
    provider: Mapped[str] = mapped_column(String(60))
    model_id: Mapped[str] = mapped_column(String(100))
    prompt: Mapped[str] = mapped_column(Text)
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    input_media_ids: Mapped[list[Any]] = mapped_column(default=list)
    provider_job_id: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[GenerationStatus] = enum_column(GenerationStatus, default=GenerationStatus.RUNNING)
    output_media_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("media_files.id"))
    cost: Mapped[float | None]
    latency_ms: Mapped[int] = mapped_column(default=0)
    attempts: Mapped[int] = mapped_column(default=1)
    error: Mapped[str | None] = mapped_column(Text)


class MediaFile(IdMixin, TimestampMixin, Base):
    __tablename__ = "media_files"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    storage_uri: Mapped[str] = mapped_column(String(1000))
    mime_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0)
    checksum_sha256: Mapped[str] = mapped_column(String(64), default="")
    width: Mapped[int | None]
    height: Mapped[int | None]
    duration_s: Mapped[float | None]
    fps: Mapped[int | None]
    has_audio: Mapped[bool] = mapped_column(default=False)


class DomainEvent(Base):
    """Outbox. Integer id doubles as the consumers' cursor."""

    __tablename__ = "domain_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[uuid.UUID] = mapped_column(index=True)
    video_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    pipeline_run_id: Mapped[uuid.UUID | None]
    client_ref: Mapped[str | None] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(60))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


DESIGN_TABLES: dict[str, type] = {"character": Character, "prop": Prop, "location": Location}
