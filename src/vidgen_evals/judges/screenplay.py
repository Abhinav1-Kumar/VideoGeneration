"""Screenplay judge: is the screenplay faithful to the request, are every shot's sections complete, and is it
detailed enough to generate from? Text only."""

from __future__ import annotations

import re

from pydantic import BaseModel

from vidgen.app import dto

from .base import JudgeCall, Production, clamp, mean

WORD = re.compile(r"[a-z]{4,}")


class CastLine(BaseModel):
    key: str
    note: str


class ScreenplayShot(BaseModel):
    number: int
    label: str
    description: str
    camera: str
    lighting: str
    duration_s: float
    transition_out: str
    location: str | None
    characters: list[CastLine]
    props: list[CastLine]


class ScreenplayDesign(BaseModel):
    key: str
    name: str
    description: str
    attributes: dict[str, str]


class ScreenplayInput(BaseModel):
    request: str  # the customer's words
    target_duration_s: float
    render_settings: dict
    title: str
    logline: str
    synopsis: str
    total_duration_s: float
    characters: list[ScreenplayDesign]
    props: list[ScreenplayDesign]
    locations: list[ScreenplayDesign]
    shots: list[ScreenplayShot]


class ShotFinding(BaseModel):
    number: int
    score: int
    missing: list[str]
    issues: list[str]


class DesignFinding(BaseModel):
    key: str
    score: int
    issues: list[str]


class ScreenplayVerdict(BaseModel):
    intent_fidelity: int
    completeness: int
    detail_adequacy: int
    coherence: int
    missing_from_brief: list[str]
    contradictions: list[str]
    shots: list[ShotFinding]
    designs: list[DesignFinding]
    summary: str


def _design(d: dto.DesignDTO) -> ScreenplayDesign:
    return ScreenplayDesign(key=d.key, name=d.name, description=d.description,
                            attributes={k: str(v) for k, v in d.attributes.items()})


def screenplay_input(p: Production) -> ScreenplayInput:
    sp = p.sp
    return ScreenplayInput(
        request=p.brief, target_duration_s=p.target_duration_s, render_settings=sp.render_settings.model_dump(),
        title=sp.title, logline=sp.logline, synopsis=sp.synopsis, total_duration_s=sp.total_duration_s,
        characters=[_design(d) for d in sp.characters], props=[_design(d) for d in sp.props],
        locations=[_design(d) for d in sp.locations],
        shots=[ScreenplayShot(
            number=s.position + 1, label=s.label, description=s.description, camera=s.camera, lighting=s.lighting,
            duration_s=s.duration_s, transition_out=s.transition_out, location=s.location.key if s.location else None,
            characters=[CastLine(key=c.key, note=c.note) for c in s.characters],
            props=[CastLine(key=c.key, note=c.note) for c in s.props]) for s in sp.shots],
    )


def mock_verdict(inp: ScreenplayInput) -> ScreenplayVerdict:
    """Checklist heuristics, so mock runs still separate thin screenplays from detailed ones."""
    request_words = set(WORD.findall(inp.request.lower()))
    text = " ".join([inp.title, inp.logline, inp.synopsis, *(s.description for s in inp.shots)]).lower()
    coverage = len(request_words & set(WORD.findall(text))) / max(1, len(request_words))
    shots = []
    for s in inp.shots:
        missing = [label for label, gap in (
            ("location", not s.location), ("characters or props", not (s.characters or s.props)),
            ("concrete visual detail", len(s.description.split()) < 10), ("camera", not s.camera.strip()),
            ("lighting", not s.lighting.strip()),
        ) if gap]
        shots.append(ShotFinding(number=s.number, score=10 - 2 * len(missing), missing=missing, issues=[]))
    designs = [DesignFinding(key=d.key, score=9 if len(d.description.split()) >= 10 else 5,
                             issues=[] if len(d.description.split()) >= 10 else ["description too thin to draw"])
               for d in (*inp.characters, *inp.props, *inp.locations)]
    length_ok = abs(inp.total_duration_s - inp.target_duration_s) <= 0.25 * inp.target_duration_s
    completeness = round(mean([s.score for s in shots]) or 0)
    return ScreenplayVerdict(
        intent_fidelity=max(1, min(10, round(3 + 7 * coverage) - (0 if length_ok else 2))),
        completeness=completeness,
        detail_adequacy=round(mean([completeness, *(d.score for d in designs)]) or 0),
        coherence=min(10, 5 + min(len(inp.shots), 4)),
        missing_from_brief=[f"'{w}' from the request" for w in sorted(request_words - set(WORD.findall(text)))[:5]],
        contradictions=[], shots=shots, designs=designs,
        summary=f"mock judge: {coverage:.0%} of the request's words appear; sections missing in "
                f"{sum(bool(s.missing) for s in shots)} of {len(shots)} shots",
    )


async def judge_screenplay(p: Production, call: JudgeCall) -> tuple[dict, dict]:
    inp = screenplay_input(p)
    v = await call("screenplay", inp, ScreenplayVerdict, lambda: mock_verdict(inp), max_tokens=8000)
    if v is None:
        return {}, {}
    metrics = {
        "screenplay_intent": clamp(v.intent_fidelity), "screenplay_completeness": clamp(v.completeness),
        "screenplay_detail": clamp(v.detail_adequacy), "screenplay_coherence": clamp(v.coherence),
        "screenplay_incomplete_shots": sum(1 for s in v.shots if s.missing),
    }
    return metrics, v.model_dump()
