"""Metric definitions. Quality comes from the LLM judges (vidgen_evals.judges); the static metrics here,
computed from the core's own records (run report + version detail), cover cost, speed, length and reliability.

Direction tells comparisons which way is better. Metrics that don't apply (e.g. prop scores for a video
without props) are left out rather than set to 0, so averages stay honest.
"""

from __future__ import annotations

from statistics import mean
from typing import Any

from vidgen.app import dto

# LLM judge scores (0-10), the main quality signal. See vidgen_evals.judges.
JUDGE_SCORES = {
    "quality_score": "quality score (mean of the judged levels)",
    "screenplay_intent": "screenplay: faithful to the request",
    "screenplay_completeness": "screenplay: every shot's sections complete",
    "screenplay_detail": "screenplay: detailed enough to generate",
    "screenplay_coherence": "screenplay: coherence",
    "shot_frames_match": "shots: frames show the shot as written",
    "shot_frames_match_min": "shots: worst shot's frames",
    "shot_cast_fidelity": "shots: cast matches the designs",
    "shot_motion_fit": "shots: motion prompt fits",
    "keyframe_intent": "keyframes: match their description",
    "keyframe_intent_min": "keyframes: worst frame",
    "keyframe_design_fidelity": "keyframes: match the designs",
    "keyframe_quality": "keyframes: technical quality",
    "keyframe_continuity": "keyframes: consistent storyboard",
    **{f"{kind}_{metric}": f"{kind}s: {text}" for kind in ("character", "prop", "location") for metric, text in (
        ("design_match", "image matches description"), ("consistency", "same across frames"),
        ("consistency_min", "least consistent one"))},
}
HIGHER_IS_BETTER = {"success_rate", *JUDGE_SCORES}
LOWER_IS_BETTER = {
    "cost_total", "cost_generation", "cost_llm", "cost_per_minute", "wall_clock_s", "duration_error",
    "generation_failure_rate", "llm_validation_retries", "screenplay_incomplete_shots", "shots_with_missing",
    "keyframes_with_missing",
}
LABELS = {
    **JUDGE_SCORES,
    "screenplay_incomplete_shots": "screenplay: shots with missing sections",
    "shots_with_missing": "shots: something written is not visible",
    "keyframes_with_missing": "keyframes: frames missing something",
    "success_rate": "success rate",
    "cost_total": "cost per video ($)",
    "cost_per_minute": "cost per output minute ($)",
    "cost_generation": "generation cost ($)",
    "cost_llm": "LLM cost ($)",
    "wall_clock_s": "wall-clock time (s)",
    "duration_error": "length error (fraction of target)",
    "output_duration_s": "output length (s)",
    "shots": "shots",
    "generations": "generations",
    "generation_failure_rate": "failed generations (fraction)",
    "llm_validation_retries": "LLM validation retries",
    "judge_cost": "judge cost ($, not system cost)",
    "judge_calls": "judge calls",
}


def result_metrics(target_duration_s: float, run: dto.RunDTO, report: dto.RunReport,
                   sp: dto.ScreenplayDTO | None, wall_clock_s: float) -> dict[str, Any]:
    gens = report.generations
    m: dict[str, Any] = {
        "succeeded": 1.0 if run.status == "succeeded" else 0.0,
        "cost_total": report.total_cost,
        "cost_generation": report.generation_cost,
        "cost_llm": report.llm_cost,
        "wall_clock_s": round(wall_clock_s, 3),
        "generations": len(gens),
        "generation_failure_rate": _ratio(sum(g.status != "succeeded" for g in gens), len(gens)),
        "llm_validation_retries": sum(1 for a in report.agent_runs if (a.error or "").startswith("validation")),
    }
    if sp is not None and sp.shots:
        m["shots"] = len(sp.shots)
        m["output_duration_s"] = sp.total_duration_s
        m["duration_error"] = round(abs(sp.total_duration_s - target_duration_s) / target_duration_s, 4)
        if run.status == "succeeded" and sp.total_duration_s:
            m["cost_per_minute"] = round(report.total_cost / (sp.total_duration_s / 60), 4)

    return m


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Average every numeric metric over results; `success_rate` from `succeeded`."""
    keys = sorted({k for r in results for k, v in r.items() if isinstance(v, int | float)})
    out: dict[str, Any] = {"results": len(results)}
    for key in keys:
        values = [r[key] for r in results if isinstance(r.get(key), int | float)]
        if values:
            out["success_rate" if key == "succeeded" else key] = round(mean(values), 4)
    return out


def _ratio(a: int, b: int) -> float:
    return round(a / b, 4) if b else 0.0


# Which judge scores measure which agent (or model). An empty list = nothing in the suites judges it yet.
# Image-based scores also depend on the image model, so they rate the agent and the model together.
AGENT_SCORES: list[tuple[str, str, list[str]]] = [
    ("Screenwriter", "writes the screenplay: shots, characters, props, locations", [
        "screenplay_intent", "screenplay_completeness", "screenplay_detail", "screenplay_coherence"]),
    ("Design images", "template prompt + image model draw each character, prop and location", [
        "character_design_match", "character_consistency", "prop_design_match", "prop_consistency",
        "location_design_match", "location_consistency", "shot_cast_fidelity"]),
    ("Keyframe Director", "plans the storyboard frames; the image model draws them", [
        "keyframe_intent", "keyframe_design_fidelity", "keyframe_quality", "keyframe_continuity",
        "shot_frames_match"]),
    ("Motion Director", "writes each shot's motion prompt (judged as text)", ["shot_motion_fit"]),
    ("Video model", "animates each shot into a clip: no judge watches video yet", []),
    ("Screenplay Editor", "plans changes to a finished video: the suites have no change requests yet", []),
]


def agent_scorecard(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Per agent: its score (mean of its judge scores present in `metrics`) and each score."""
    rows = []
    for agent, does, keys in AGENT_SCORES:
        params = {k: metrics[k] for k in keys if isinstance(metrics.get(k), int | float)}
        rows.append({"agent": agent, "does": does, "params": params,
                     "score": round(mean(params.values()), 2) if params else None})
    return rows
