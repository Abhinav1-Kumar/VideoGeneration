from __future__ import annotations

import re

from .base import Agent
from .schemas import Attribute, CastOut, DesignOut, ScreenplayDoc, ScreenwriterInput, ShotOut

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,63}$")
CAMERAS = ["Wide establishing shot, slow push in", "Medium shot, gentle handheld follow", "Close-up, static camera",
           "Over-the-shoulder medium shot, slow pan", "Low-angle wide shot, slow tilt up"]


def snap_duration(value: float, allowed: list[float]) -> float:
    return min(allowed, key=lambda a: (abs(a - value), -a)) if allowed else value


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


class ScreenwriterAgent(Agent[ScreenwriterInput, ScreenplayDoc]):
    """Writes the whole screenplay from the user's request: shots with their sections, and the characters,
    props and locations they use."""

    name = "screenwriter"
    input_schema = ScreenwriterInput
    output_schema = ScreenplayDoc

    def mock(self, inp: ScreenwriterInput) -> ScreenplayDoc:
        note = f" ({inp.feedback})" if inp.feedback else ""
        if inp.previous is not None:  # a rewrite after review: keep the structure, apply the comment
            doc = inp.previous.model_copy(deep=True)
            for shot in doc.shots:
                shot.description = f"{shot.description}{note}"
            return doc
        d = snap_duration(6.0, inp.allowed_shot_durations_s or [6.0])
        n = max(1, round(inp.target_duration_s / d))
        beats = sentences(inp.request) or [inp.request]
        words = inp.request.split()
        title = " ".join(words[:6]).rstrip(".,") or "Untitled"
        return ScreenplayDoc(
            title=title, logline=beats[0], synopsis=inp.request,
            characters=[DesignOut(key="hero", name="The protagonist", attributes=[
                Attribute(name="wardrobe", value="the same outfit in every shot")],
                description=f"The main character of: {beats[0]} Adult, medium build, short dark hair, "
                            "wearing a plain navy jacket and grey trousers.")],
            props=[DesignOut(key="key_prop", name="The key object", attributes=[],
                             description=f"The object the story turns on: {beats[0]} Small, worn, brass-coloured.")],
            locations=[DesignOut(key="main_location", name="Main location", attributes=[],
                                 description=f"The setting of: {beats[0]} Open space, natural materials, "
                                             "soft daylight.")],
            shots=[ShotOut(
                label=f"Shot {i + 1}", description=f"{beats[i % len(beats)]}{note}", camera=CAMERAS[i % len(CAMERAS)],
                lighting="Soft natural daylight, calm mood", duration_s=d, transition_out="cut",
                location_key="main_location", characters=[CastOut(key="hero", note="carries the action")],
                props=[CastOut(key="key_prop", note="in hand")] if i == 0 else [],
            ) for i in range(n)],
        )

    def validate(self, inp: ScreenwriterInput, out: ScreenplayDoc) -> str | None:
        return validate_doc(out, inp.allowed_shot_durations_s, inp.target_duration_s)


def validate_doc(doc: ScreenplayDoc, allowed: list[float], target_s: float | None) -> str | None:
    if not doc.shots:
        return "at least one shot is required"
    keys = [d.key for d in (*doc.characters, *doc.props, *doc.locations)]
    bad = [k for k in keys if not KEY_RE.match(k)]
    if bad:
        return f"keys must be lowercase slugs: {bad}"
    if len(keys) != len(set(keys)):
        return "keys must be unique across characters, props and locations"
    chars, props, places = ({d.key for d in doc.characters}, {d.key for d in doc.props},
                            {d.key for d in doc.locations})
    for i, s in enumerate(doc.shots, 1):
        if s.location_key is not None and s.location_key not in places:
            return f"shot {i}: unknown location {s.location_key!r}"
        if unknown := sorted({c.key for c in s.characters} - chars):
            return f"shot {i}: unknown characters {unknown}"
        if unknown := sorted({p.key for p in s.props} - props):
            return f"shot {i}: unknown props {unknown}"
    if allowed and all(s.duration_s not in allowed for s in doc.shots):
        return f"shot durations must be one of {allowed}"
    if target_s:
        total = sum(snap_duration(s.duration_s, allowed) for s in doc.shots)
        if not 0.6 * target_s <= total <= 1.4 * target_s:
            return f"total duration {total:g}s is too far from the target {target_s:g}s"
    return None
