"""Comparing two eval runs (A = baseline, B = candidate) and gating regressions."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from statistics import mean
from typing import Any

from .metrics import HIGHER_IS_BETTER, JUDGE_SCORES, LABELS, LOWER_IS_BETTER
from .models import EvalRun
from .store import EvalStore

CASE_COLUMNS = ["succeeded", "quality_score", "screenplay_completeness", "shot_frames_match", "keyframe_continuity",
                "character_consistency", "cost_total", "duration_error"]
SCORE_METRICS = tuple(JUDGE_SCORES)  # gated by max_score_drop


@dataclass
class MetricDelta:
    key: str
    label: str
    a: float | None
    b: float | None
    delta: float | None
    pct: float | None  # relative change in percent (None when A is 0 or missing)
    direction: str | None  # "higher" | "lower" is better; None = informational
    verdict: str | None  # better | worse | same | None


@dataclass
class CaseRow:
    case_id: str
    a: dict[str, float]
    b: dict[str, float]


@dataclass
class Comparison:
    a: dict[str, Any]
    b: dict[str, Any]
    metrics: list[MetricDelta]
    cases: list[CaseRow]
    warnings: list[str] = field(default_factory=list)

    def metric(self, key: str) -> MetricDelta | None:
        return next((m for m in self.metrics if m.key == key), None)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GateThresholds:
    max_cost_increase_pct: float = 10.0
    max_latency_increase_pct: float | None = 50.0
    min_success_rate: float | None = None  # None: must not be lower than A's
    max_score_drop: float = 0.5  # points on the 0-10 judge scales


def _run_info(run: EvalRun) -> dict[str, Any]:
    return {"id": str(run.id), "label": run.label, "suite": run.suite, "config_name": run.config_name,
            "status": run.status, "repeats": run.repeats, "started_at": run.started_at.isoformat()}


def compare_runs(store: EvalStore, run_a: str, run_b: str) -> Comparison:
    a, b = store.run(run_a), store.run(run_b)
    warnings = []
    if a.suite != b.suite:
        warnings.append(f"different suites ({a.suite} vs {b.suite}): only shared cases are compared per case")
    elif a.suite_checksum != b.suite_checksum:
        warnings.append("the suite file changed between the two runs")
    ja, jb = (a.config or {}).get("judges") or {}, (b.config or {}).get("judges") or {}
    if ja.get("model") != jb.get("model"):
        warnings.append(f"judged by different models ({ja.get('model')} vs {jb.get('model')}): scores are not comparable")
    changed = sorted(k for k in set(ja.get("prompts", {})) | set(jb.get("prompts", {}))
                     if ja.get("prompts", {}).get(k) != jb.get("prompts", {}).get(k))
    if changed:
        warnings.append(f"judge prompts changed between the runs ({', '.join(changed)}): those scores are not comparable")
    for run in (a, b):
        if run.status != "done":
            warnings.append(f"run {run.label} is {run.status}")
    sa, sb = a.summary or {}, b.summary or {}

    metrics = []
    order = list(LABELS)
    for key in sorted(set(sa) | set(sb), key=lambda k: (0, order.index(k), "") if k in LABELS else (1, 0, k)):
        if key == "results":
            continue
        va, vb = sa.get(key), sb.get(key)
        delta = round(vb - va, 6) if va is not None and vb is not None else None
        pct = round(100 * delta / abs(va), 2) if delta is not None and va else None
        direction = "higher" if key in HIGHER_IS_BETTER else "lower" if key in LOWER_IS_BETTER else None
        metrics.append(MetricDelta(key, LABELS.get(key, key), va, vb, delta, pct, direction,
                                   _verdict(va, vb, direction)))

    ra, rb = _by_case(store.results(a.id)), _by_case(store.results(b.id))
    cases = [CaseRow(case, ra.get(case, {}), rb.get(case, {})) for case in sorted(set(ra) | set(rb))]
    return Comparison(_run_info(a), _run_info(b), metrics, cases, warnings)


def gate(comparison: Comparison, t: GateThresholds) -> list[str]:
    """Reasons B regresses against A beyond the thresholds; empty means B passes."""
    failures = []
    success = comparison.metric("success_rate")
    if success and success.b is not None:
        floor = t.min_success_rate if t.min_success_rate is not None else (success.a or 0.0)
        if success.b < floor - 1e-9:
            failures.append(f"success rate {success.b:.0%} is below {floor:.0%}")
    for key, limit, what in (("cost_total", t.max_cost_increase_pct, "cost per video"),
                             ("wall_clock_s", t.max_latency_increase_pct, "wall-clock time")):
        m = comparison.metric(key)
        if limit is not None and m and m.pct is not None and m.pct > limit:
            failures.append(f"{what} up {m.pct:.1f}% (limit {limit:.0f}%)")
    for key in SCORE_METRICS:
        m = comparison.metric(key)
        if m and m.delta is not None and -m.delta > t.max_score_drop:
            failures.append(f"{m.label} dropped {-m.delta:.2f} (limit {t.max_score_drop})")
        elif m and m.a is not None and m.b is None:
            failures.append(f"{m.label} is missing in the candidate run")
    return failures


def _verdict(a: float | None, b: float | None, direction: str | None) -> str | None:
    if a is None or b is None or direction is None:
        return None
    if abs(b - a) <= max(1e-9, 0.005 * abs(a)):
        return "same"
    return "better" if (b > a) == (direction == "higher") else "worse"


def _by_case(results) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        grouped.setdefault(r.case_id, []).append(r.metrics or {})
    for case, rows in grouped.items():
        out[case] = {}
        for col in CASE_COLUMNS:
            values = [row[col] for row in rows if isinstance(row.get(col), int | float)]
            if values:
                out[case][col] = round(mean(values), 4)
    return out
