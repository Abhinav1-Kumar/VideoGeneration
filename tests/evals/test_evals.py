"""Eval framework: runs in isolated workspaces, LLM judges, metrics, comparison, gate, CLI."""

import asyncio
from pathlib import Path

import pytest
from typer.testing import CliRunner

from vidgen_evals.compare import GateThresholds, compare_runs, gate
from vidgen_evals.definitions import EvalConfig, load_config, load_suite
from vidgen_evals.runner import EvalRunner
from vidgen_evals.settings import EvalSettings
from vidgen_evals.store import EvalStore


@pytest.fixture
def store(settings):
    s = EvalStore(settings.database_url)
    yield s
    s.close()


@pytest.fixture
def runner(store, settings, tmp_path):
    return EvalRunner(store, settings, EvalSettings(workspace_root=tmp_path / "evals", _env_file=None))


def run(runner, suite, config, **kw):
    return asyncio.run(runner.run(load_suite(suite) if isinstance(suite, str) else suite,
                                  load_config(config) if isinstance(config, str) else config, **kw))


def test_bundled_definitions_load():
    for name in ("smoke", "consistency"):
        assert load_suite(name).cases
    fast = load_config("fast-video")
    assert fast.render == {"video_model": "veo-3.1-fast"}
    tweaked = fast.with_overrides(["max_generation_attempts=3", "render.resolution=1080p"])
    assert tweaked.settings["max_generation_attempts"] == 3 and tweaked.render["resolution"] == "1080p"
    with pytest.raises(ValueError):
        EvalConfig(name="bad", settings={"database_url": "sqlite://"})  # storage is not tunable


def test_run_compare_and_gate(runner, store, settings):
    base = run(runner, "smoke", "baseline", case_ids=["lighthouse", "sneaker-ad"], label="base")
    fast = run(runner, "smoke", "fast-video", case_ids=["lighthouse", "sneaker-ad"], label="fast")

    results = store.results(base)
    assert [r.case_id for r in results] == ["lighthouse", "sneaker-ad"]
    assert all(r.status == "succeeded" for r in results)
    m = results[0].metrics
    for key in ("cost_total", "cost_per_minute", "wall_clock_s", "duration_error", "generations", "quality_score",
                "screenplay_intent", "screenplay_completeness", "shot_frames_match", "shot_cast_fidelity",
                "keyframe_intent", "keyframe_continuity", "character_design_match", "character_consistency",
                "prop_design_match", "location_consistency", "judge_calls", "judge_cost"):
        assert key in m, key
    art = results[0].artifacts
    assert art["shots"] and art["video"]["path"] and art["characters"][0]["image"]["path"]
    trace = art["trace"]
    assert [a["agent"] for a in trace["agent_runs"]] == ["screenwriter", "keyframe_director", "motion_director"]
    assert trace["agent_runs"][0]["input"]["input"]["request"] and trace["agent_runs"][0]["output"]["shots"]
    assert {g["subject_type"] for g in trace["generations"]} == {"character", "prop", "location", "keyframe", "shot"}
    assert trace["events"][0]["type"] == "run.started"

    report = (Path(store.run(base).workspace) / "report.md").read_text()
    for text in ("## Scores by agent", "Screenwriter", "Keyframe Director", "Motion Director", "not evaluated",
                 "## Case `lighthouse`", "Input JSON", "Output JSON", "Judge: screenplay", "Judge: shots",
                 "Event timeline", "## Appendix: the agents' fixed system prompts", "Mocked: agents"):
        assert text in report, text

    run_a, run_b = store.run(base), store.run(fast)
    assert run_a.summary["success_rate"] == 1.0
    # the snapshot records what ran: effective settings and every prompt's checksum
    assert run_b.config["render"] == {"video_model": "veo-3.1-fast"}
    assert set(run_a.config["judges"]["prompts"]) == {"screenplay", "shot", "keyframe", "continuity", "character",
                                                      "prop", "location"}
    assert run_a.config["prompts"]["screenwriter"] == run_b.config["prompts"]["screenwriter"]
    # each run has its own core database and media folder
    workspace = Path(run_a.workspace)
    assert (workspace / "core.db").exists() and workspace.parent == runner.eval_settings.workspace_root.resolve()
    assert run_a.workspace != run_b.workspace

    c = compare_runs(store, "fast", "base")  # B = the default video model, which costs more
    cost = c.metric("cost_total")
    assert cost.b > cost.a and cost.verdict == "worse"
    assert c.metric("success_rate").verdict == "same"
    assert {row.case_id for row in c.cases} == {"lighthouse", "sneaker-ad"}

    failures = gate(c, GateThresholds(max_cost_increase_pct=10, max_latency_increase_pct=None))
    assert any("cost per video" in f for f in failures)
    # (mock judge scores hash the images, so they move at random between configs: allow any drop here)
    assert gate(c, GateThresholds(max_cost_increase_pct=1000, max_latency_increase_pct=None,
                                  max_score_drop=10)) == []
    # identical configurations never regress against themselves
    again = run(runner, "smoke", "baseline", case_ids=["lighthouse", "sneaker-ad"], label="again")
    assert gate(compare_runs(store, base, again), GateThresholds(max_latency_increase_pct=None)) == []


def test_prompt_override_is_recorded(runner, store):
    custom = EvalConfig(name="custom-writer", prompts={"screenwriter": "Write very short screenplays."})
    run_id = run(runner, "consistency", custom, case_ids=["barista"])
    (result,) = store.results(run_id)
    assert result.status == "succeeded" and len(result.artifacts["shots"]) == 3
    snapshot = store.run(run_id).config
    assert snapshot["prompt_overrides"] == ["screenwriter"]
    baseline = run(runner, "consistency", "baseline", case_ids=["barista"])
    assert store.run(baseline).config["prompts"]["screenwriter"] != snapshot["prompts"]["screenwriter"]


def test_failures_are_recorded_and_gated(runner, store):
    base = run(runner, "smoke", "baseline", case_ids=["alpine-dawn"])
    broken = load_config("baseline").with_overrides(["mock_provider_failure_rate=1.0", "max_generation_attempts=1"])
    bad = run(runner, "smoke", broken, case_ids=["alpine-dawn"])
    (result,) = store.results(bad)
    assert result.status == "failed" and result.error
    assert store.run(bad).summary["success_rate"] == 0.0
    assert any("success rate" in f for f in gate(compare_runs(store, base, bad), GateThresholds()))


def test_cli(tmp_path, monkeypatch):
    from vidgen_evals.cli import app

    monkeypatch.setenv("VIDGEN_DATABASE_URL", f"sqlite:///{tmp_path / 'main.db'}")
    monkeypatch.setenv("VIDGEN_MEDIA_ROOT", str(tmp_path / "media"))
    monkeypatch.setenv("VIDGEN_EVAL_WORKSPACE_ROOT", str(tmp_path / "evals"))
    monkeypatch.setenv("VIDGEN_LLM_BACKEND", "mock")
    monkeypatch.setenv("VIDGEN_PROVIDER_BACKEND", "mock")
    monkeypatch.chdir(tmp_path)  # no .env from the repo
    cli = CliRunner()

    assert "smoke" in cli.invoke(app, ["suites"]).output
    assert "fast-video" in cli.invoke(app, ["configs"]).output
    r = cli.invoke(app, ["run", "smoke", "--case", "sneaker-ad", "--label", "one"])
    assert r.exit_code == 0, r.output
    r = cli.invoke(app, ["run", "smoke", "--case", "sneaker-ad", "--config", "fast-video",
                         "--set", "max_generation_attempts=3", "--label", "two"])
    assert r.exit_code == 0, r.output
    assert "one" in cli.invoke(app, ["list"]).output
    r = cli.invoke(app, ["compare", "one", "two"])
    assert r.exit_code == 0 and "cost per video" in r.output, r.output
    assert cli.invoke(app, ["gate", "two", "one"]).exit_code == 1  # the default video model costs more
    r = cli.invoke(app, ["gate", "two", "one", "--max-cost-increase", "1000", "--max-latency-increase", "-1",
                         "--max-score-drop", "10"])  # mock judge scores are noise
    assert r.exit_code == 0, r.output
    r = cli.invoke(app, ["inspect", "one", "sneaker-ad"])
    for section in ("Screenplay", "Shots", "Keyframes", "Characters", "Props", "Locations"):
        assert section in r.output, r.output
    r = cli.invoke(app, ["run", "smoke", "--case", "sneaker-ad", "--judge", "none", "--label", "static"])
    assert r.exit_code == 0, r.output
    assert cli.invoke(app, ["run", "smoke", "--judge", "vibes"]).exit_code == 1
    assert cli.invoke(app, ["show", "nope"]).exit_code == 1
    r = cli.invoke(app, ["test", "--case", "sneaker-ad"])
    assert r.exit_code == 0 and "Scores by agent" in r.output and "report.md" in r.output, r.output
    r = cli.invoke(app, ["report", "one"])
    assert r.exit_code == 0 and Path(r.output.strip().replace("\n", "")).exists(), r.output
    assert any((tmp_path / "evals").glob("*/core.db"))  # the runs used their own workspaces


def test_judges_see_the_right_images(runner, store, settings):
    """Each judge makes its own calls with the right attachments."""
    from vidgen.llm import MockLLMClient

    llm = MockLLMClient()
    runner.judge_llm = llm
    run_id = run(runner, "consistency", "baseline", case_ids=["barista"])
    (result,) = store.results(run_id)
    j = result.judgements
    assert set(j) == {"screenplay", "shot", "keyframe", "character", "prop", "location"}

    def calls(phrase):
        return [r for r in llm.calls if phrase in r.system]

    screenplay, shots, frames = calls("review screenplays"), calls("one shot of"), calls("one storyboard frame")
    storyboard = calls("full storyboard")
    characters, props, locations = calls("one character"), calls("one prop"), calls("one location")
    assert len(screenplay) == 1 and not screenplay[0].images  # text only
    assert len(shots) == 3  # 18 s / 6 s
    labels = [i.label for i in shots[0].images]
    assert labels[:2] == ["Frame 0", "Frame 1"] and any(x.startswith("Reference: ") for x in labels[2:])
    assert len(frames) == 4  # 3 shots -> 4 boundary frames
    assert frames[0].images[0].label == "Frame 0" and "Reference: The protagonist (character)" in \
        [i.label for i in frames[0].images]
    assert len(storyboard) == 1 and len(storyboard[0].images) == 4
    assert (len(characters), len(props), len(locations)) == (1, 1, 1)
    hero = characters[0]
    assert hero.images[0].label.startswith("Reference") and sum(i.label.startswith("Frame") for i in hero.images) == 4
    assert result.metrics["judge_calls"] == len(llm.calls) == 12

    assert [s["number"] for s in j["screenplay"]["shots"]] == [1, 2, 3]
    assert [s["number"] for s in j["shot"]["shots"]] == [1, 2, 3]
    assert len(j["keyframe"]["frames"]) == 4 and j["keyframe"]["storyboard"] is not None
    assert [c["key"] for c in j["character"]["characters"]] == ["hero"]
    assert [p["key"] for p in j["prop"]["props"]] == ["key_prop"]


def test_screenplay_judge_flags_thin_screenplays():
    """The mock screenplay judge applies the per-shot section checklist: thin screenplays score lower."""
    from vidgen_evals.judges.screenplay import CastLine, ScreenplayDesign, ScreenplayInput, ScreenplayShot, mock_verdict

    ana = ScreenplayDesign(key="ana", name="Ana", attributes={},
                           description="Woman in her thirties, long red hair in a braid, green wool coat, brown boots.")
    lake = ScreenplayDesign(key="lake", name="Lake", attributes={},
                            description="A still alpine lake with a pebble shore, pine forest and morning mist.")

    def doc(shots, designs):
        return ScreenplayInput(request="Ana walks to a lake at dawn and touches the water.", target_duration_s=12,
                               render_settings={}, title="Dawn", logline="", synopsis="", total_duration_s=12,
                               characters=[d for d in designs if d.key == "ana"], props=[],
                               locations=[d for d in designs if d.key == "lake"], shots=shots)

    full = doc([ScreenplayShot(number=n, label="", description=text, camera="Wide, slow push in",
                               lighting="Soft golden dawn light", duration_s=6, transition_out="cut", location="lake",
                               characters=[CastLine(key="ana", note="walks")], props=[])
                for n, text in ((1, "Ana walks along the misty lake shore at dawn, soft light on the calm water."),
                                (2, "Ana kneels on the pebbles and touches the cold water, ripples spreading out."))],
               [ana, lake])
    thin = doc([ScreenplayShot(number=n, label="", description=text, camera="", lighting="", duration_s=6,
                               transition_out="cut", location=None, characters=[], props=[])
                for n, text in ((1, "Ana at the lake."), (2, "Ana and water."))],
               [ana.model_copy(update={"description": "A woman."})])
    f, t = mock_verdict(full), mock_verdict(thin)
    assert f.completeness > t.completeness and f.detail_adequacy > t.detail_adequacy
    assert all(not s.missing for s in f.shots)
    assert {"location", "camera", "lighting", "characters or props"} <= set(t.shots[0].missing)
