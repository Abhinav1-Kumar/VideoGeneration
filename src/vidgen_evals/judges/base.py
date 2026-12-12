"""Shared plumbing for the LLM judges.

A judge reads one screenplay version as the core produced it (the screenplay, its design images, keyframes and
clips), calls the judge model once per item with the relevant images attached, and returns scores plus findings.
Prompts are files next to this module; their checksums are recorded with every eval run, since scores from
different judge prompts or models are not comparable.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from vidgen.app import dto
from vidgen.llm import LLMClient, LLMImage, LLMRequest

PROMPTS = Path(__file__).parent / "prompts"
T = TypeVar("T", bound=BaseModel)

ImageLoader = Callable[[dto.MediaDTO | None, str], LLMImage | None]


def prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text()


def prompt_checksums() -> dict[str, str]:
    return {p.stem: hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in sorted(PROMPTS.glob("*.md"))}


def clamp(score: int | float | None) -> int | None:
    return None if score is None else max(0, min(10, int(round(score))))


def seeded(*parts: Any) -> bytes:
    """Deterministic bytes for mock verdicts (same inputs, same scores)."""
    return hashlib.sha256("|".join(map(str, parts)).encode()).digest()


def mean(values: list[float | int | None]) -> float | None:
    present = [v for v in values if v is not None]
    return round(sum(present) / len(present), 3) if present else None


@dataclass
class Production:
    """Everything the judges look at for one produced video: its screenplay version."""

    brief: str  # the customer's words
    target_duration_s: float
    sp: dto.ScreenplayDTO
    image: ImageLoader  # media → LLMImage (None if missing or not an image)

    def designs(self) -> dict[str, dto.DesignDTO]:
        return {d.key: d for d in (*self.sp.characters, *self.sp.props, *self.sp.locations)}

    def design_image(self, key: str) -> LLMImage | None:
        d = self.designs().get(key)
        return self.image(d.image, f"Reference: {d.name} ({d.kind})") if d else None

    def frame_image(self, position: int) -> LLMImage | None:
        kf = next((k for k in self.sp.keyframes if k.position == position), None)
        return self.image(kf.image, f"Frame {position}") if kf else None

    def shot_lines(self, position: int) -> list[str]:
        """The shots frame `position` ends and starts."""
        return [f"{'ends' if s.position == position - 1 else 'starts'} shot {s.position + 1}: {s.description}"
                for s in self.sp.shots if s.position in (position - 1, position)]


@dataclass
class JudgeCall:
    """Counts calls and cost across the judges of one production."""

    llm: LLMClient
    semaphore: asyncio.Semaphore
    cost: float = 0.0
    calls: int = 0
    errors: list[str] = field(default_factory=list)

    async def __call__(self, name: str, user: BaseModel, schema: type[T], mock: Callable[[], T],
                       images: list[LLMImage] | None = None, max_tokens: int = 4000) -> T | None:
        async with self.semaphore:
            try:
                result = await self.llm.complete(LLMRequest(
                    system=prompt(name), user=user.model_dump_json(indent=2), output_schema=schema, name=f"judge:{name}",
                    mock_response=mock, images=images or [], max_tokens=max_tokens))
            except Exception as exc:  # noqa: BLE001 - one failed judgement must not sink the eval
                self.errors.append(f"{name}: {type(exc).__name__}: {exc}")
                return None
        self.calls += 1
        self.cost += result.cost
        return result.output
