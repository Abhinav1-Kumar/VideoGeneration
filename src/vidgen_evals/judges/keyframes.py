"""Keyframe judges: each frame against its description and the designs of what it shows (one call per frame,
with images), then the whole storyboard for consistency (one call, all frames)."""

from __future__ import annotations

import asyncio

from pydantic import BaseModel

from vidgen.app import dto
from vidgen.llm import LLMImage

from .base import JudgeCall, Production, clamp, mean, seeded

MAX_FRAMES_IN_STORYBOARD = 40


class ExpectedDesign(BaseModel):
    key: str
    kind: str
    name: str
    description: str


class KeyframeInput(BaseModel):
    position: int
    intended: str
    prompt: str
    shots: list[str]  # "starts shot 2: …", "ends shot 1: …"
    expected: list[ExpectedDesign]  # the characters, props and location it should show
    reference_images: list[str]  # labels of the attached design images, in order


class KeyframeVerdict(BaseModel):
    intent_match: int
    design_fidelity: int | None
    quality: int
    missing: list[str]
    issues: list[str]


class ContinuityInput(BaseModel):
    frames: list[str]  # "Frame 0: <intended>"
    shots: list[str]


class ContinuityBreak(BaseModel):
    position: int
    issue: str


class ContinuityVerdict(BaseModel):
    style_consistency: int
    lighting_consistency: int
    character_consistency: int
    setting_continuity: int
    breaks: list[ContinuityBreak]
    summary: str


def _mock_frame(inp: KeyframeInput, images: list[LLMImage]) -> KeyframeVerdict:
    h = seeded(inp.intended, *(i.data[:64] + i.data[-64:] for i in images[:1]))
    missing = [e.name for e in inp.expected if h[3 + len(e.key) % 20] % 9 == 0]
    return KeyframeVerdict(intent_match=5 + h[0] % 6, design_fidelity=(5 + h[1] % 6) if inp.expected else None,
                           quality=6 + h[2] % 5, missing=missing, issues=[])


def _mock_storyboard(inp: ContinuityInput) -> ContinuityVerdict:
    h = seeded(*inp.frames)
    return ContinuityVerdict(style_consistency=6 + h[0] % 5, lighting_consistency=5 + h[1] % 6,
                             character_consistency=5 + h[2] % 6, setting_continuity=5 + h[3] % 6,
                             breaks=[ContinuityBreak(position=h[4] % len(inp.frames), issue="mock: lighting jump")]
                             if h[1] % 6 < 2 and inp.frames else [],
                             summary="mock judge: scores are hash-based")


async def _judge_frame(p: Production, call: JudgeCall, kf: dto.KeyframeDTO) -> dict | None:
    frame = p.frame_image(kf.position)
    if frame is None:
        return {"position": kf.position, "skipped": "no image"}
    designs = p.designs()
    expected = [ExpectedDesign(key=d.key, kind=d.kind, name=d.name, description=d.description)
                for key in kf.element_keys if (d := designs.get(key))]
    refs = [img for e in expected if (img := p.design_image(e.key))]
    inp = KeyframeInput(position=kf.position, intended=kf.description, prompt=kf.prompt,
                        shots=p.shot_lines(kf.position), expected=expected, reference_images=[r.label for r in refs])
    images = [frame, *refs]
    v = await call("keyframe", inp, KeyframeVerdict, lambda: _mock_frame(inp, images), images=images)
    if v is None:
        return None
    return {"position": kf.position, "intent_match": clamp(v.intent_match),
            "design_fidelity": clamp(v.design_fidelity) if expected else None, "quality": clamp(v.quality),
            "missing": v.missing, "issues": v.issues}


async def judge_keyframes(p: Production, call: JudgeCall) -> tuple[dict, dict]:
    frames = p.sp.keyframes
    if not frames:
        return {}, {}
    per_frame = [f for f in await asyncio.gather(*(_judge_frame(p, call, kf) for kf in frames)) if f]
    scored = [f for f in per_frame if "intent_match" in f]

    images = [img for kf in frames[:MAX_FRAMES_IN_STORYBOARD] if (img := p.frame_image(kf.position))]
    storyboard = None
    if len(images) >= 2:
        inp = ContinuityInput(frames=[f"Frame {kf.position}: {kf.description}" for kf in frames],
                              shots=[f"Shot {s.position + 1} ({s.duration_s:g}s): {s.description}" for s in p.sp.shots])
        storyboard = await call("continuity", inp, ContinuityVerdict, lambda: _mock_storyboard(inp), images=images)

    metrics = {
        "keyframe_intent": mean([f["intent_match"] for f in scored]),
        "keyframe_intent_min": min((f["intent_match"] for f in scored), default=None),
        "keyframe_design_fidelity": mean([f["design_fidelity"] for f in scored]),
        "keyframe_quality": mean([f["quality"] for f in scored]),
        "keyframes_with_missing": sum(1 for f in scored if f["missing"]),
    }
    if storyboard is not None:
        metrics["keyframe_continuity"] = mean([storyboard.style_consistency, storyboard.lighting_consistency,
                                               storyboard.character_consistency, storyboard.setting_continuity])
    findings = {"frames": per_frame, "storyboard": storyboard.model_dump() if storyboard else None}
    return {k: v for k, v in metrics.items() if v is not None}, findings
