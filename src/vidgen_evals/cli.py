"""`vg-eval`: run eval suites, compare runs, gate regressions.

    vg-eval test                                     # test run: the `smoke` suite, every judge, writes report.md
    vg-eval report <run>                             # (re)write a run's report.md and print its path
    vg-eval suites                                   # bundled suites
    vg-eval run smoke --config baseline              # run a suite (prints the run id)
    vg-eval run smoke --config fast-video --set default_image_model=flux-2-pro
    vg-eval inspect <run> <case>                     # the LLM judges' findings for one video
    vg-eval compare <run-a> <run-b>                  # metric deltas, overall and per case
    vg-eval gate <baseline-run> <candidate-run>      # exit code 1 on regression (CI)
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from vidgen.config import Settings
from vidgen.logs import configure_logging

from .compare import CASE_COLUMNS, GateThresholds, compare_runs, gate
from .definitions import bundled_configs, bundled_suites, load_config, load_suite
from .metrics import LABELS, agent_scorecard
from .report import write_report
from .runner import EvalRunner
from .settings import EvalSettings
from .store import EvalNotFound, EvalStore

app = typer.Typer(help="Evaluate the video pipeline: run suites, compare configurations, gate regressions.",
                  no_args_is_help=True)
console = Console()


def _store() -> tuple[EvalStore, Settings, EvalSettings]:
    core, ev = Settings(), EvalSettings()
    configure_logging(core, console_level="WARNING")  # agent/judge inputs and outputs go to the log file
    return EvalStore(ev.eval_database_url(core), create_schema=core.auto_create_schema), core, ev


def _run_or_exit(store: EvalStore, key: str):
    try:
        return store.run(key)
    except EvalNotFound as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc


def _fmt(value: Any) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)


@app.command()
def suites() -> None:
    """List the bundled suites."""
    t = Table("suite", "cases", "description")
    for s in bundled_suites():
        t.add_row(s.name, ", ".join(c.id for c in s.cases), s.description)
    console.print(t)


@app.command()
def configs() -> None:
    """List the bundled configurations."""
    t = Table("config", "settings", "render", "prompts", "description")
    for c in bundled_configs():
        t.add_row(c.name, json.dumps(c.settings), json.dumps(c.render), ", ".join(c.prompts), c.description)
    console.print(t)


@app.command()
def run(
    suite: Annotated[str, typer.Argument(help="Bundled suite name or path to a suite .json")],
    config: Annotated[str, typer.Option("--config", "-c", help="Bundled config name or .json path")] = "baseline",
    set_: Annotated[list[str] | None, typer.Option("--set", help="Override: key=value or render.key=value")] = None,
    case: Annotated[list[str] | None, typer.Option("--case", help="Only these case ids")] = None,
    repeats: Annotated[int, typer.Option(help="Runs per case (variance)")] = 1,
    label: Annotated[str | None, typer.Option(help="Name for this run")] = None,
    judge: Annotated[list[str] | None, typer.Option(
        help="LLM judges to run: screenplay, shot, keyframe, character, prop, location (repeat; 'none' for static "
             "metrics only). Default: VIDGEN_EVAL_JUDGES, all six")] = None,
) -> None:
    """Run every case of SUITE under CONFIG, score it (static metrics + LLM judges) and store the results."""
    store, core_settings, ev = _store()
    try:
        s, cfg = load_suite(suite), load_config(config).with_overrides(set_ or [])
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    runner = EvalRunner(store, core_settings, ev)
    console.print(f"Running suite [bold]{s.name}[/bold] ({len(s.cases)} cases) with config [bold]{cfg.name}[/bold]")
    judges = None if not judge else [] if judge == ["none"] else judge
    try:
        run_id = asyncio.run(runner.run(s, cfg, label=label, repeats=repeats, case_ids=case or None, judges=judges,
                                        progress=console.print))
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from exc
    _print_run(store, str(run_id))


@app.command()
def test(
    suite: Annotated[str, typer.Option(help="Bundled suite name or path to a suite .json")] = "smoke",
    config: Annotated[str, typer.Option("--config", "-c", help="Bundled config name or .json path")] = "baseline",
    case: Annotated[list[str] | None, typer.Option("--case", help="Only these case ids")] = None,
) -> None:
    """Test run: produce every case of the test suite with the current prompts and models, score each agent with
    every judge, print the scorecard and write report.md (the full flow of every case, with each agent's JSON)."""
    run(suite=suite, config=config, set_=None, case=case, repeats=1, label=None, judge=None)


@app.command()
def report(run_id: str, out: Annotated[str | None, typer.Option(help="Write here instead of the workspace")] = None,
           ) -> None:
    """(Re)write the report.md of RUN_ID and print its path."""
    store, _, _ = _store()
    r = _run_or_exit(store, run_id)
    console.print(str(write_report(store, r.id, Path(out) if out else None)))


@app.command("list")
def list_runs(limit: int = 30) -> None:
    """Recent eval runs."""
    store, _, _ = _store()
    t = Table("id", "label", "suite", "config", "status", "results", "success", "cost/video", "started")
    for r in store.runs(limit):
        sm = r.summary or {}
        t.add_row(str(r.id)[:8], r.label, r.suite, r.config_name, r.status, _fmt(sm.get("results")),
                  _fmt(sm.get("success_rate")), _fmt(sm.get("cost_total")), r.started_at.strftime("%Y-%m-%d %H:%M"))
    console.print(t)


@app.command()
def show(run_id: str) -> None:
    """Summary and per-case results of one run."""
    store, _, _ = _store()
    _print_run(store, run_id)


def _print_run(store: EvalStore, key: str) -> None:
    r = _run_or_exit(store, key)
    console.print(f"[bold]{r.label}[/bold]  id {r.id}  status {r.status}  workspace {r.workspace}")
    if r.error:
        console.print(f"[red]{r.error}[/red]")
    t = Table("metric", "mean")
    for k, v in (r.summary or {}).items():
        t.add_row(LABELS.get(k, k), _fmt(v))
    console.print(t)
    t = Table("agent", "score (0-10)", "parameters", title="Scores by agent")
    for row in agent_scorecard(r.summary or {}):
        t.add_row(row["agent"], _fmt(row["score"]),
                  "\n".join(f"{LABELS.get(k, k)}: {_fmt(v)}" for k, v in row["params"].items()) or row["does"])
    console.print(t)
    t = Table("case", "rep", "status", *CASE_COLUMNS[1:], "title / error")
    for col in t.columns[:3]:
        col.no_wrap = True
    for res in store.results(r.id):
        m = res.metrics or {}
        t.add_row(res.case_id, str(res.repeat), res.status, *[_fmt(m.get(c)) for c in CASE_COLUMNS[1:]],
                  res.error or (res.artifacts or {}).get("title") or "")
    console.print(t)
    report_path = Path(r.workspace) / "report.md"
    if report_path.exists():
        console.print(f"Report (full flow of every case): {report_path}")


@app.command()
def inspect(run_id: str, case: str, repeat: int = 0) -> None:
    """What the LLM judges found in one video: per screenplay, shot, frame, character, prop and location."""
    store, _, _ = _store()
    r = _run_or_exit(store, run_id)
    res = next((x for x in store.results(r.id) if x.case_id == case and x.repeat == repeat), None)
    if res is None:
        console.print(f"[red]no result for case {case!r} (repeat {repeat}) in {r.label}[/red]")
        raise typer.Exit(1)
    j, m = res.judgements or {}, res.metrics or {}
    console.print(f"[bold]{case}[/bold] in {r.label}: {res.status}"
                  f"  quality {_fmt(m.get('quality_score'))}  cost {_fmt(m.get('cost_total'))}")
    if res.error:
        console.print(f"[red]{res.error}[/red]")

    if sp := j.get("screenplay"):
        console.rule("Screenplay")
        console.print(f"intent {sp['intent_fidelity']} · completeness {sp['completeness']} · "
                      f"detail {sp['detail_adequacy']} · coherence {sp['coherence']}")
        console.print(sp["summary"])
        for item in sp["missing_from_brief"]:
            console.print(f"  [yellow]missing from the request:[/yellow] {item}")
        for item in sp["contradictions"]:
            console.print(f"  [red]contradicts the request:[/red] {item}")
        t = Table("shot", "score", "missing sections", "issues")
        for s in sp["shots"]:
            t.add_row(str(s["number"]), str(s["score"]), "; ".join(s["missing"]), "; ".join(s["issues"]))
        console.print(t)
        for d in sp["designs"]:
            if d["issues"]:
                console.print(f"  {d['key']} ({d['score']}): {'; '.join(d['issues'])}")

    if shots := j.get("shot"):
        console.rule("Shots")
        t = Table("shot", "start frame", "end frame", "cast", "motion", "missing", "issues")
        for s in shots["shots"]:
            if "skipped" in s:
                t.add_row(str(s["number"]), "–", "–", "–", "–", s["skipped"], "")
                continue
            t.add_row(str(s["number"]), _fmt(s["start_frame_match"]), _fmt(s["end_frame_match"]),
                      _fmt(s["cast_fidelity"]), _fmt(s["motion_prompt_fit"]), "; ".join(s["missing"]),
                      "; ".join(s["issues"]))
        console.print(t)

    if kf := j.get("keyframe"):
        console.rule("Keyframes")
        t = Table("frame", "intent", "designs", "quality", "missing", "issues")
        for f in kf["frames"]:
            if "skipped" in f:
                t.add_row(str(f["position"]), "–", "–", "–", f["skipped"], "")
                continue
            t.add_row(str(f["position"]), _fmt(f["intent_match"]), _fmt(f["design_fidelity"]),
                      _fmt(f["quality"]), "; ".join(f["missing"]), "; ".join(f["issues"]))
        console.print(t)
        if c := kf.get("storyboard"):
            console.print(f"storyboard: style {c['style_consistency']} · lighting {c['lighting_consistency']} · "
                          f"characters {c['character_consistency']} · setting {c['setting_continuity']}")
            for b in c["breaks"]:
                console.print(f"  [yellow]frame {b['position']}:[/yellow] {b['issue']}")

    for kind, items in (("character", "characters"), ("prop", "props"), ("location", "locations")):
        if not (found := j.get(kind)):
            continue
        console.rule(items.capitalize())
        t = Table(kind, "design", "consistency", "frames that drift", "issues")
        for d in found[items]:
            if "skipped" in d:
                t.add_row(d["key"], "–", "–", d["skipped"], "")
                continue
            drift = "; ".join(f"{c['position']}: {c['issue'] or 'absent'}" for c in d["frames"]
                              if not (c["present"] and c["matches"]))
            t.add_row(d["key"], _fmt(d["design_match"]), _fmt(d["consistency"]), drift, "; ".join(d["issues"]))
        console.print(t)
    for err in j.get("errors", []):
        console.print(f"[red]judge error:[/red] {err}")


@app.command()
def compare(run_a: str, run_b: str) -> None:
    """Compare run B (candidate) against run A (baseline)."""
    store, _, _ = _store()
    _run_or_exit(store, run_a), _run_or_exit(store, run_b)
    c = compare_runs(store, run_a, run_b)
    console.print(f"A = {c.a['label']} ({c.a['config_name']})\nB = {c.b['label']} ({c.b['config_name']})")
    for w in c.warnings:
        console.print(f"[yellow]! {w}[/yellow]")
    colors = {"better": "green", "worse": "red", "same": "dim"}
    t = Table("metric", "A", "B", "Δ", "Δ%", "")
    for m in c.metrics:
        style = colors.get(m.verdict or "", "")
        t.add_row(m.label, _fmt(m.a), _fmt(m.b), _fmt(m.delta), _fmt(m.pct),
                  f"[{style}]{m.verdict}[/{style}]" if m.verdict else "")
    console.print(t)
    t = Table("case", *[f"{col} A→B" for col in CASE_COLUMNS])
    for row in c.cases:
        t.add_row(row.case_id, *[f"{_fmt(row.a.get(col))} → {_fmt(row.b.get(col))}" for col in CASE_COLUMNS])
    console.print(t)


@app.command("gate")
def gate_cmd(
    baseline: str, candidate: str,
    max_cost_increase: Annotated[float, typer.Option(help="Percent")] = 10.0,
    max_latency_increase: Annotated[float | None, typer.Option(help="Percent; omit check with a negative value")] = 50.0,
    min_success_rate: Annotated[float | None, typer.Option(help="0-1; default: not below the baseline")] = None,
    max_score_drop: Annotated[float, typer.Option(help="Points on the 0-10 judge scales")] = 0.5,
) -> None:
    """Exit with code 1 if CANDIDATE regresses against BASELINE (for CI)."""
    store, _, _ = _store()
    _run_or_exit(store, baseline), _run_or_exit(store, candidate)
    c = compare_runs(store, baseline, candidate)
    failures = gate(c, GateThresholds(
        max_cost_increase_pct=max_cost_increase,
        max_latency_increase_pct=None if max_latency_increase is not None and max_latency_increase < 0
        else max_latency_increase,
        min_success_rate=min_success_rate, max_score_drop=max_score_drop))
    for w in c.warnings:
        console.print(f"[yellow]! {w}[/yellow]")
    if failures:
        for f in failures:
            console.print(f"[red]✗ {f}[/red]")
        raise typer.Exit(1)
    console.print("[green]✓ no regression[/green]")
