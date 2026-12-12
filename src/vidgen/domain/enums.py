from __future__ import annotations

from enum import StrEnum


class UserStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    DELETED = "deleted"


class ProjectStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class ScreenplayStatus(StrEnum):
    """Where a screenplay version is in production. A `*_review` status means that review is open."""

    WRITING = "writing"
    SCREENPLAY_REVIEW = "screenplay_review"
    DESIGNING = "designing"
    DESIGN_REVIEW = "design_review"
    KEYFRAMING = "keyframing"
    KEYFRAME_REVIEW = "keyframe_review"
    ANIMATING = "animating"
    ASSEMBLING = "assembling"
    FINAL_REVIEW = "final_review"
    READY = "ready"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Transition(StrEnum):
    CUT = "cut"
    FADE = "fade"
    DISSOLVE = "dissolve"


class Stage(StrEnum):
    SCREENPLAY = "screenplay"
    DESIGNS = "designs"
    KEYFRAMES = "keyframes"
    CLIPS = "clips"
    ASSEMBLY = "assembly"


class Review(StrEnum):
    SCREENPLAY = "screenplay"
    DESIGNS = "designs"
    KEYFRAMES = "keyframes"
    FINAL = "final"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_FOR_HUMAN = "waiting_for_human"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class GenerationKind(StrEnum):
    IMAGE = "image"
    VIDEO = "video"


class GenerationStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    MODERATED = "moderated"
