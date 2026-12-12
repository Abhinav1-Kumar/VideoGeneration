"""Input and output schemas for every agent.

Output schemas are sent to the model as structured-output JSON schemas, so they stay simple: no free-form
dicts, no numeric constraints. Business rules are checked in each agent's validate().
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# ----------------------------------------------------------------------------- the screenplay document


class Attribute(BaseModel):
    name: str
    value: str


class DesignOut(BaseModel):
    """A character, prop or location."""

    key: str  # lowercase slug, unique across characters, props and locations
    name: str
    description: str
    attributes: list[Attribute]


class CastOut(BaseModel):
    key: str
    note: str  # what this character does / how this prop is used in the shot


class ShotOut(BaseModel):
    label: str
    description: str  # what happens
    camera: str  # framing, angle, movement
    lighting: str  # light, time of day, mood
    duration_s: float
    transition_out: Literal["cut", "fade", "dissolve"]
    location_key: str | None
    characters: list[CastOut]
    props: list[CastOut]


class ScreenplayDoc(BaseModel):
    title: str
    logline: str
    synopsis: str
    characters: list[DesignOut]
    props: list[DesignOut]
    locations: list[DesignOut]
    shots: list[ShotOut]


# ----------------------------------------------------------------------------- screenwriter


class ScreenwriterInput(BaseModel):
    request: str  # the user's words
    target_duration_s: float
    allowed_shot_durations_s: list[float]
    style_guide: dict[str, Any] = Field(default_factory=dict)
    feedback: str | None = None  # the user's comment on `previous` at the screenplay review
    previous: ScreenplayDoc | None = None


# ----------------------------------------------------------------------------- screenplay editor (changes)


class NumberedShot(ShotOut):
    number: int  # 1-based, as users say it
    starts_at_s: float


class FrameSummary(BaseModel):
    position: int  # 0 = opening frame of shot 1, i = between shot i and i+1, N = closing frame
    description: str


class EditorInput(BaseModel):
    request: str  # the user's words
    title: str
    logline: str
    synopsis: str
    characters: list[DesignOut]
    props: list[DesignOut]
    locations: list[DesignOut]
    shots: list[NumberedShot]
    keyframes: list[FrameSummary]
    allowed_shot_durations_s: list[float]
    feedback: str | None = None  # the user's comment on `previous_plan` at the screenplay review
    previous_plan: ChangePlan | None = None


class ShotEdit(BaseModel):
    shot_number: int
    description: str  # the complete new text of each section
    camera: str
    lighting: str
    duration_s: float


class DesignEdit(BaseModel):
    key: str  # a character, prop or location
    description: str  # the complete new description


class FrameRedo(BaseModel):
    position: int
    note: str


class ClipRedo(BaseModel):
    shot_number: int
    note: str


class ChangePlan(BaseModel):
    summary: str
    shot_edits: list[ShotEdit]
    design_edits: list[DesignEdit]
    frame_redos: list[FrameRedo]
    clip_redos: list[ClipRedo]


EditorInput.model_rebuild()

# ----------------------------------------------------------------------------- keyframes


class DesignRef(BaseModel):
    key: str
    kind: Literal["character", "prop", "location"]
    name: str
    description: str


class KeyframeInput(BaseModel):
    aspect_ratio: str
    style_guide: dict[str, Any] = Field(default_factory=dict)
    shots: list[NumberedShot]
    designs: list[DesignRef]
    existing: list[FrameSummary]  # frames that are already planned (keep them consistent)
    plan_positions: list[int]  # the frames to describe now
    feedback: str | None = None


class KeyframeOut(BaseModel):
    position: int
    description: str
    prompt: str
    element_keys: list[str]


class KeyframeOutput(BaseModel):
    keyframes: list[KeyframeOut]


# ----------------------------------------------------------------------------- motion


class MotionShotInput(BaseModel):
    number: int
    description: str
    camera: str
    duration_s: float
    start_frame: str
    end_frame: str
    note: str | None = None  # from a clip redo ("slower", "camera pushes in")


class MotionInput(BaseModel):
    generate_audio: bool
    style_guide: dict[str, Any] = Field(default_factory=dict)
    shots: list[MotionShotInput]
    feedback: str | None = None


class MotionShotOut(BaseModel):
    number: int
    motion_prompt: str


class MotionOutput(BaseModel):
    shots: list[MotionShotOut]
