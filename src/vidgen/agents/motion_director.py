from __future__ import annotations

from .base import Agent
from .schemas import MotionInput, MotionOutput, MotionShotOut


class MotionDirectorAgent(Agent[MotionInput, MotionOutput]):
    """Writes the concise, shot-level prompt the video model receives with the start and end frames."""

    name = "motion_director"
    input_schema = MotionInput
    output_schema = MotionOutput

    def mock(self, inp: MotionInput) -> MotionOutput:
        return MotionOutput(shots=[MotionShotOut(
            number=s.number,
            motion_prompt=(f"{s.description} {s.camera}. Smooth, continuous motion from the opening composition "
                           f"to the closing composition over {s.duration_s:g} seconds."
                           + (f" {s.note}." if s.note else "")),
        ) for s in inp.shots])

    def validate(self, inp: MotionInput, out: MotionOutput) -> str | None:
        expected, got = sorted(s.number for s in inp.shots), sorted(s.number for s in out.shots)
        if got != expected:
            return f"expected one motion prompt per shot {expected}, got {got}"
        return None
