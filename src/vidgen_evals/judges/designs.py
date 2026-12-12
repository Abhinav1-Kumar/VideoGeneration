"""Character, prop and location judges: for each one, does its design image match its description, and is it the
same in every frame that shows it? One call per character, prop or location, with its image and those frames.
The three share this code but each has its own prompt, since what "the same" means differs (a face and outfit,
an object's shape and material, a place's layout and light)."""

from __future__ import annotations

import asyncio
from functools import partial

from pydantic import BaseModel

from vidgen.app import dto
from vidgen.llm import LLMImage

from .base import JudgeCall, Production, clamp, mean, seeded

MAX_FRAMES = 12
LISTS = {"character": "characters", "prop": "props", "location": "locations"}


class DesignInput(BaseModel):
    key: str
    name: str
    description: str
    attributes: dict[str, str]
    in_shots: list[str]  # "Shot 2: <what it does there>"
    reference_image: str | None
    frames: list[str]  # "Frame 3: <intended>" for every attached frame


class FrameCheck(BaseModel):
    position: int
    present: bool
    matches: bool
    issue: str


class DesignVerdict(BaseModel):
    design_match: int | None
    consistency: int | None
    frames: list[FrameCheck]
    issues: list[str]


def _mock(inp: DesignInput, images: list[LLMImage], positions: list[int]) -> DesignVerdict:
    h = seeded(inp.key, inp.description, *(i.data[-64:] for i in images))
    checks = [FrameCheck(position=pos, present=True, matches=h[3 + n % 25] % 5 != 0,
                         issue="" if h[3 + n % 25] % 5 else "mock: looks different from the design")
              for n, pos in enumerate(positions)]
    consistency = None if not checks else max(1, 10 - 2 * sum(not c.matches for c in checks) - h[1] % 2)
    return DesignVerdict(design_match=(6 + h[0] % 5) if inp.reference_image else None, consistency=consistency,
                         frames=checks, issues=[] if inp.reference_image else ["no design image"])


def _in_shots(p: Production, key: str) -> list[str]:
    lines = []
    for s in p.sp.shots:
        for c in ([s.location] if s.location else []) + s.characters + s.props:
            if c.key == key:
                lines.append(f"Shot {s.position + 1}: {c.note or s.description}")
    return lines


async def _judge_one(p: Production, call: JudgeCall, kind: str, d: dto.DesignDTO) -> dict | None:
    ref = p.design_image(d.key)
    frames = [(kf.position, img) for kf in p.sp.keyframes
              if d.key in kf.element_keys and (img := p.frame_image(kf.position))][:MAX_FRAMES]
    images = [*([ref] if ref else []), *(img for _, img in frames)]
    if not images:
        return {"key": d.key, "name": d.name, "skipped": "no images"}
    descriptions = {kf.position: kf.description for kf in p.sp.keyframes}
    inp = DesignInput(key=d.key, name=d.name, description=d.description,
                      attributes={k: str(v) for k, v in d.attributes.items()}, in_shots=_in_shots(p, d.key),
                      reference_image=ref.label if ref else None,
                      frames=[f"Frame {pos}: {descriptions[pos]}" for pos, _ in frames])
    v = await call(kind, inp, DesignVerdict, lambda: _mock(inp, images, [pos for pos, _ in frames]), images=images)
    if v is None:
        return None
    return {"key": d.key, "name": d.name, "design_match": clamp(v.design_match),
            "consistency": clamp(v.consistency) if frames else None,
            "frames": [c.model_dump() for c in v.frames], "issues": v.issues}


async def judge_designs(kind: str, p: Production, call: JudgeCall) -> tuple[dict, dict]:
    items = getattr(p.sp, LISTS[kind])
    if not items:
        return {}, {}
    results = [r for r in await asyncio.gather(*(_judge_one(p, call, kind, d) for d in items)) if r]
    scored = [r for r in results if "design_match" in r]
    metrics = {
        f"{kind}_design_match": mean([r["design_match"] for r in scored]),
        f"{kind}_consistency": mean([r["consistency"] for r in scored]),
        f"{kind}_consistency_min": min((r["consistency"] for r in scored if r["consistency"] is not None),
                                       default=None),
    }
    return {k: v for k, v in metrics.items() if v is not None}, {LISTS[kind]: results}


judge_characters = partial(judge_designs, "character")
judge_props = partial(judge_designs, "prop")
judge_locations = partial(judge_designs, "location")
