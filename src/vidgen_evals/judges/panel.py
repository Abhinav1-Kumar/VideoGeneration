"""Runs the enabled judges on one production and merges their scores into eval metrics."""

from __future__ import annotations

import asyncio

from vidgen.llm import LLMClient

from .base import JudgeCall, Production, mean
from .designs import judge_characters, judge_locations, judge_props
from .keyframes import judge_keyframes
from .screenplay import judge_screenplay
from .shot import judge_shots

JUDGES = {"screenplay": judge_screenplay, "shot": judge_shots, "keyframe": judge_keyframes,
          "character": judge_characters, "prop": judge_props, "location": judge_locations}

# The scores that make up each judge's level; `quality_score` is the mean of the levels.
LEVELS = {
    "screenplay": ("screenplay_intent", "screenplay_completeness", "screenplay_detail", "screenplay_coherence"),
    "shot": ("shot_frames_match", "shot_cast_fidelity", "shot_motion_fit"),
    "keyframe": ("keyframe_intent", "keyframe_design_fidelity", "keyframe_quality", "keyframe_continuity"),
    "character": ("character_design_match", "character_consistency"),
    "prop": ("prop_design_match", "prop_consistency"),
    "location": ("location_design_match", "location_consistency"),
}


class JudgePanel:
    def __init__(self, llm: LLMClient, enabled: list[str] | None = None, concurrency: int = 4):
        unknown = set(enabled or []) - set(JUDGES)
        if unknown:
            raise ValueError(f"unknown judges {sorted(unknown)}; choose from {sorted(JUDGES)}")
        self.llm = llm
        self.enabled = [j for j in JUDGES if enabled is None or j in enabled]
        self.concurrency = concurrency

    async def evaluate(self, production: Production) -> tuple[dict, dict]:
        """Returns (metrics, findings). Findings hold every per-shot, per-frame and per-design verdict."""
        call = JudgeCall(self.llm, asyncio.Semaphore(self.concurrency))
        outcomes = await asyncio.gather(*(JUDGES[name](production, call) for name in self.enabled))
        metrics: dict = {}
        findings: dict = {}
        for name, (m, f) in zip(self.enabled, outcomes, strict=True):
            metrics.update(m)
            if f:
                findings[name] = f
        levels = [mean([metrics.get(k) for k in LEVELS[name]]) for name in self.enabled]
        if any(v is not None for v in levels):
            metrics["quality_score"] = mean(levels)
        metrics.update(judge_cost=round(call.cost, 6), judge_calls=call.calls)
        if call.errors:
            findings["errors"] = call.errors
        return metrics, findings
