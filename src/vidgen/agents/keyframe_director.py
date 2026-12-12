from __future__ import annotations

from .base import Agent
from .schemas import KeyframeInput, KeyframeOut, KeyframeOutput


class KeyframeDirectorAgent(Agent[KeyframeInput, KeyframeOutput]):
    """Describes boundary frames: for N shots, frame i ends shot i and starts shot i+1 (0 and N are the ends)."""

    name = "keyframe_director"
    input_schema = KeyframeInput
    output_schema = KeyframeOutput

    def mock(self, inp: KeyframeInput) -> KeyframeOutput:
        n = len(inp.shots)
        style = inp.style_guide.get("visual_style", "cinematic")
        frames = []
        for i in inp.plan_positions:
            shot = inp.shots[min(i, n - 1)]
            moment = "Opening frame" if i == 0 else ("Closing frame" if i == n else f"Frame between shot {i} and {i + 1}")
            description = f"{moment}: {shot.description}" + (f" ({inp.feedback})" if inp.feedback else "")
            keys = ([shot.location_key] if shot.location_key else []) + [c.key for c in shot.characters] \
                + [p.key for p in shot.props]
            frames.append(KeyframeOut(position=i, description=description,
                                      prompt=f"{style}, {inp.aspect_ratio} frame. {shot.camera}. {shot.lighting}. "
                                             f"{description}", element_keys=keys))
        return KeyframeOutput(keyframes=frames)

    def validate(self, inp: KeyframeInput, out: KeyframeOutput) -> str | None:
        got = sorted(k.position for k in out.keyframes)
        if got != sorted(inp.plan_positions):
            return f"describe exactly the frames {sorted(inp.plan_positions)}, got {got}"
        known = {d.key for d in inp.designs}
        if unknown := sorted({k for f in out.keyframes for k in f.element_keys} - known):
            return f"unknown element keys: {unknown}"
        return None
