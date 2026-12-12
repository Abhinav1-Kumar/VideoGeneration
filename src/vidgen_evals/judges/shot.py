"""Shot judge, one call per shot: do its start and end frames show the shot as written, with its location,
characters and props matching their designs, and does the motion prompt fit? Images: the two frames, then the
design images of what is in the shot."""

from __future__ import annotations

import asyncio

from pydantic import BaseModel

from vidgen.app import dto
from vidgen.llm import LLMImage

from .base import JudgeCall, Production, clamp, mean, seeded


class CastMember(BaseModel):
    key: str
    kind: str
    name: str
    description: str
    note: str  # what it does in this shot


class ShotInput(BaseModel):
    number: int
    description: str
    camera: str
    lighting: str
    duration_s: float
    motion_prompt: str | None
    start_frame: str  # its description
    end_frame: str
    cast: list[CastMember]
    images: list[str]  # labels of the attached images, in order


class ShotVerdict(BaseModel):
    start_frame_match: int
    end_frame_match: int
    cast_fidelity: int | None
    motion_prompt_fit: int | None
    missing: list[str]
    issues: list[str]


def _cast(p: Production, shot: dto.ShotDTO) -> list[CastMember]:
    designs = p.designs()
    links = ([shot.location] if shot.location else []) + shot.characters + shot.props
    return [CastMember(key=c.key, kind=designs[c.key].kind, name=c.name, description=designs[c.key].description,
                       note=c.note) for c in links if c.key in designs]


def _mock(inp: ShotInput, images: list[LLMImage]) -> ShotVerdict:
    h = seeded(inp.description, *(i.data[-64:] for i in images[:2]))
    return ShotVerdict(start_frame_match=5 + h[0] % 6, end_frame_match=5 + h[1] % 6,
                       cast_fidelity=(5 + h[2] % 6) if inp.cast else None,
                       motion_prompt_fit=(6 + h[3] % 5) if inp.motion_prompt else None,
                       missing=[c.name for c in inp.cast if h[4 + len(c.key) % 20] % 9 == 0], issues=[])


async def _judge_shot(p: Production, call: JudgeCall, shot: dto.ShotDTO) -> dict | None:
    frames = {k.position: k for k in p.sp.keyframes}
    start, end = p.frame_image(shot.position), p.frame_image(shot.position + 1)
    if start is None or end is None:
        return {"number": shot.position + 1, "skipped": "frames missing"}
    cast = _cast(p, shot)
    refs = [img for c in cast if (img := p.design_image(c.key))]
    images = [start, end, *refs]
    inp = ShotInput(number=shot.position + 1, description=shot.description, camera=shot.camera,
                    lighting=shot.lighting, duration_s=shot.duration_s, motion_prompt=shot.motion_prompt,
                    start_frame=frames[shot.position].description, end_frame=frames[shot.position + 1].description,
                    cast=cast, images=[i.label for i in images])
    v = await call("shot", inp, ShotVerdict, lambda: _mock(inp, images), images=images)
    if v is None:
        return None
    return {"number": inp.number, "start_frame_match": clamp(v.start_frame_match),
            "end_frame_match": clamp(v.end_frame_match), "cast_fidelity": clamp(v.cast_fidelity),
            "motion_prompt_fit": clamp(v.motion_prompt_fit), "missing": v.missing, "issues": v.issues}


async def judge_shots(p: Production, call: JudgeCall) -> tuple[dict, dict]:
    if not p.sp.shots:
        return {}, {}
    results = [r for r in await asyncio.gather(*(_judge_shot(p, call, s) for s in p.sp.shots)) if r]
    scored = [r for r in results if "start_frame_match" in r]
    frames = [mean([r["start_frame_match"], r["end_frame_match"]]) for r in scored]
    metrics = {
        "shot_frames_match": mean(frames),
        "shot_frames_match_min": min(frames, default=None),
        "shot_cast_fidelity": mean([r["cast_fidelity"] for r in scored]),
        "shot_motion_fit": mean([r["motion_prompt_fit"] for r in scored]),
        "shots_with_missing": sum(1 for r in scored if r["missing"]),
    }
    return {k: v for k, v in metrics.items() if v is not None}, {"shots": results}
