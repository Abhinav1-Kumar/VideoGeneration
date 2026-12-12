"""The test log of an eval run: `report.md` in the run's workspace (next to the media it links to).

It reads only the eval tables, so `vg-eval report <run>` can rewrite it at any time. Contents:
overall scores, a scorecard per agent, a row per case, then for each case the whole flow from the user's prompt to
the final video: per stage, what each agent received and returned (full JSON), what each image or video model was
asked (prompt, parameters, output file) and what the judges scored. The fixed system prompts are at the end.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .metrics import AGENT_SCORES, LABELS, agent_scorecard
from .models import EvalResult, EvalRun
from .store import EvalStore

# stage → (title, agents, generation subject types, judges)
STAGES: list[tuple[str, str, list[str], list[str], list[str]]] = [
    ("screenplay", "Screenplay", ["screenwriter", "screenplay_editor"], [], ["screenplay"]),
    ("designs", "Designs (characters, props, locations)", [], ["character", "prop", "location"],
     ["character", "prop", "location"]),
    ("keyframes", "Keyframes (storyboard)", ["keyframe_director"], ["keyframe"], ["keyframe"]),
    ("clips", "Clips", ["motion_director"], ["shot"], ["shot"]),
    ("assembly", "Assembly (final video)", [], [], []),
]
AGENT_TITLES = {"screenwriter": "Screenwriter", "screenplay_editor": "Screenplay Editor",
                "keyframe_director": "Keyframe Director", "motion_director": "Motion Director"}
OVERALL = ["quality_score", "success_rate", "cost_total", "wall_clock_s", "duration_error", "output_duration_s",
           "generation_failure_rate", "llm_validation_retries", "judge_cost"]


def write_report(store: EvalStore, run_id: uuid.UUID | str, path: Path | None = None) -> Path:
    run = store.run(run_id)
    results = store.results(run.id)
    path = path or Path(run.workspace) / "report.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(run, results), encoding="utf-8")
    return path


def render(run: EvalRun, results: list[EvalResult]) -> str:
    cfg = run.config or {}
    judges = cfg.get("judges") or {}
    out: list[str] = [f"# Eval report: {run.label}", ""]
    out += _bullets({
        "run id": f"`{run.id}`", "status": run.status, "suite": run.suite, "configuration": run.config_name,
        "started": _time(run.started_at), "finished": _time(run.finished_at),
        "agents' LLM": (cfg.get("models") or {}).get("llm"),
        "image / video provider": (cfg.get("models") or {}).get("provider"),
        "image model / video model": " / ".join(str((cfg.get("settings") or {}).get(k)) for k in (
            "default_image_model", "default_video_model")),
        "judges": f"{', '.join(judges.get('enabled', []))} (model {judges.get('model')})",
        "workspace": f"`{run.workspace}`",
    })
    if run.error:
        out += ["", f"**Run failed:** {run.error}"]
    mocked = [what for what, model in (("agents", (cfg.get("models") or {}).get("llm", "")),
                                       ("judges", judges.get("model", "")),
                                       ("image/video provider", (cfg.get("models") or {}).get("provider", "")))
              if str(model).startswith("mock")]
    if mocked:
        out += ["", f"> **Mocked: {', '.join(mocked)}.** Mock agents return fixed templates and mock judges return "
                    "deterministic placeholder scores, so these numbers test the plumbing, not quality. "
                    "Set real backends in `config.txt` for real scores."]

    summary = run.summary or {}
    out += ["", "## Overall", "", "| metric | value |", "|---|---|"]
    out += [f"| {LABELS.get(k, k)} | {_f(summary.get(k))} |" for k in OVERALL if k in summary]

    out += ["", "## Scores by agent", "",
            "Each score is 0–10, averaged over the cases; an agent's score is the mean of its parameters.", "",
            "| agent | what it does | score | parameters |", "|---|---|---|---|"]
    for row in agent_scorecard(summary):
        params = "<br>".join(f"{LABELS.get(k, k)}: {_f(v)}" for k, v in row["params"].items()) or "not evaluated"
        out.append(f"| **{row['agent']}** | {row['does']} | {_f(row['score'])} | {params} |")

    out += ["", "## Cases", "", "| case | status | quality | " + " | ".join(a for a, _, k in AGENT_SCORES if k)
            + " | cost ($) | time (s) | title / error |", "|---" * (6 + sum(1 for *_, k in AGENT_SCORES if k)) + "|"]
    for res in results:
        m = res.metrics or {}
        scores = {r["agent"]: r["score"] for r in agent_scorecard(m)}
        out.append(f"| [{res.case_id}](#case-{_anchor(res.case_id, res.repeat)}) | {res.status} | "
                   f"{_f(m.get('quality_score'))} | "
                   + " | ".join(_f(scores.get(a)) for a, _, k in AGENT_SCORES if k)
                   + f" | {_f(m.get('cost_total'))} | {_f(m.get('wall_clock_s'))} | "
                   f"{_cell(res.error or (res.artifacts or {}).get('title') or '')} |")

    for res in results:
        out += _case(res)

    texts = cfg.get("prompt_texts") or {}
    if texts:
        out += ["", "## Appendix: the agents' fixed system prompts", "",
                "Every agent call sends one of these as the system prompt, and its input JSON as the user message.", ""]
        for agent, body in texts.items():
            out += [f"### {AGENT_TITLES.get(agent, agent)} (`{agent}`, checksum `{(cfg.get('prompts') or {}).get(agent, '')[:16]}`)",
                    "", "```markdown", body.rstrip(), "```", ""]
    if judges.get("prompts"):
        out += ["### Judge prompts", "", "Files in `src/vidgen_evals/judges/prompts/` (checksums): "
                + ", ".join(f"{k} `{v}`" for k, v in judges["prompts"].items()), ""]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------------------------------- one case


def _case(res: EvalResult) -> list[str]:
    case, m, art, j = res.case or {}, res.metrics or {}, res.artifacts or {}, res.judgements or {}
    trace = art.get("trace") or {}
    out = ["", "---", "", f'<a id="case-{_anchor(res.case_id, res.repeat)}"></a>',
           f"## Case `{res.case_id}`" + (f" (repeat {res.repeat + 1})" if res.repeat else ""), ""]
    out += ["**User prompt:**", "", "> " + str(case.get("brief", "")).replace("\n", "\n> "), ""]
    out += _bullets({
        "target length": f"{_f(case.get('target_duration_s'))} s", "render settings": _compact(case.get("render_settings")),
        "style guide": _compact(case.get("style_guide")), "status": res.status + (f": {res.error}" if res.error else ""),
        "title": art.get("title"), "logline": art.get("logline"),
        "final video": _link(art.get("video")), "output length": f"{_f(m.get('output_duration_s'))} s",
        "quality score": _f(m.get("quality_score")), "cost": f"${_f(m.get('cost_total'))}",
        "wall-clock time": f"{_f(m.get('wall_clock_s'))} s",
    })
    card = agent_scorecard(m)
    out += ["", "| agent | score | parameters |", "|---|---|---|"]
    for row in card:
        params = ", ".join(f"{LABELS.get(k, k)} {_f(v)}" for k, v in row["params"].items()) or "not evaluated"
        out.append(f"| {row['agent']} | {_f(row['score'])} | {params} |")

    agent_runs, gens = trace.get("agent_runs") or [], trace.get("generations") or []
    for n, (key, title, agents, subjects, judge_names) in enumerate(STAGES, 1):
        out += ["", f"### {n}. {title}"]
        runs = [a for a in agent_runs if a.get("agent") in agents]
        for a in runs:
            out += _agent_call(a)
        stage_gens = [g for g in gens if g.get("subject_type") in subjects]
        if stage_gens:
            out += _generations(stage_gens)
        if key == "assembly":
            out += ["", f"Final video: {_link(art.get('video'))}"]
        for name in judge_names:
            if name in j:
                out += _JUDGE_RENDER[name](j[name])
        if not runs and not stage_gens and key != "assembly":
            out += ["", "_Nothing ran in this stage._"]
    for err in j.get("errors", []):
        out += ["", f"**Judge error:** {err}"]

    if events := trace.get("events"):
        out += ["", "### Event timeline", "", "| t (s) | event | details |", "|---|---|---|"]
        t0 = _parse(events[0].get("created_at"))
        for e in events:
            t = _parse(e.get("created_at"))
            dt = f"{(t - t0).total_seconds():.2f}" if t and t0 else "–"
            out.append(f"| {dt} | {e.get('type')} | {_cell(_compact(e.get('payload')), 160)} |")
    return out


def _agent_call(a: dict[str, Any]) -> list[str]:
    inp = a.get("input") or {}
    head = (f"**Agent: {AGENT_TITLES.get(a.get('agent'), a.get('agent'))}** (attempt {inp.get('attempt', 1)}) · "
            f"model `{a.get('model')}` · {a.get('input_tokens')} in / {a.get('output_tokens')} out tokens · "
            f"${_f(a.get('cost'))} · {a.get('latency_ms')} ms · system prompt `{str(a.get('prompt_checksum'))[:16]}` "
            "(see appendix)")
    out = ["", head]
    if inp.get("previous_error"):
        out += ["", f"Retried because the previous answer was rejected: {inp['previous_error']}"]
    if a.get("error"):
        out += ["", f"**Error:** {a['error']}"]
    out += ["", _details("Input JSON (user message)", _json(inp.get("input", inp))),
            "", _details("Output JSON", _json(a.get("output")))]
    return out


def _generations(gens: list[dict[str, Any]]) -> list[str]:
    out = ["", "**Image / video model calls**", "",
           "| subject | model | status | attempts | cost ($) | time (ms) | references | output |", "|---|---|---|---|---|---|---|---|"]
    for g in gens:
        out.append(f"| {g.get('subject')} | {g.get('provider')}:{g.get('model_id')} | {g.get('status')} | "
                   f"{g.get('attempts')} | {_f(g.get('cost'))} | {g.get('latency_ms')} | "
                   f"{len(g.get('input_media_ids') or [])} | {_link(g.get('output'))} |")
    body = "\n\n".join(f"**{g.get('subject')}**" + (f" (error: {g['error']})" if g.get("error") else "")
                       + f"\n\n```text\n{g.get('prompt', '')}\n```\n\nparameters: `{_compact(g.get('params'))}`"
                       for g in gens)
    return out + ["", _details("Prompts and parameters sent", body)]


# ---------------------------------------------------------------------------------------------------- judges


def _judge_screenplay(sp: dict[str, Any]) -> list[str]:
    out = ["", "**Judge: screenplay**: " + ", ".join(
        f"{k.replace('_', ' ')} {_f(sp.get(k))}" for k in ("intent_fidelity", "completeness", "detail_adequacy",
                                                         "coherence")), "", f"> {sp.get('summary', '')}"]
    out += [f"- missing from the request: {x}" for x in sp.get("missing_from_brief", [])]
    out += [f"- contradicts the request: {x}" for x in sp.get("contradictions", [])]
    if shots := sp.get("shots"):
        out += ["", "| shot | score | missing sections | issues |", "|---|---|---|---|"]
        out += [f"| {s.get('number')} | {_f(s.get('score'))} | {_cell('; '.join(s.get('missing', [])))} | "
                f"{_cell('; '.join(s.get('issues', [])))} |" for s in shots]
    out += [f"- design `{d.get('key')}` ({_f(d.get('score'))}): {'; '.join(d['issues'])}"
            for d in sp.get("designs", []) if d.get("issues")]
    return out + ["", _details("Judge output JSON", _json(sp))]


def _judge_shots(found: dict[str, Any]) -> list[str]:
    out = ["", "**Judge: shots** (frames vs the written shot, cast vs designs, motion prompt fit)", "",
           "| shot | start frame | end frame | cast | motion prompt | missing | issues |", "|---|---|---|---|---|---|---|"]
    for s in found.get("shots", []):
        if "skipped" in s:
            out.append(f"| {s.get('number')} | – | – | – | – | {s['skipped']} | |")
            continue
        out.append(f"| {s.get('number')} | {_f(s.get('start_frame_match'))} | {_f(s.get('end_frame_match'))} | "
                   f"{_f(s.get('cast_fidelity'))} | {_f(s.get('motion_prompt_fit'))} | "
                   f"{_cell('; '.join(s.get('missing', [])))} | {_cell('; '.join(s.get('issues', [])))} |")
    return out + ["", _details("Judge output JSON", _json(found))]


def _judge_keyframes(kf: dict[str, Any]) -> list[str]:
    out = ["", "**Judge: keyframes**", "", "| frame | matches description | matches designs | quality | missing | issues |",
           "|---|---|---|---|---|---|"]
    for f in kf.get("frames", []):
        if "skipped" in f:
            out.append(f"| {f.get('position')} | – | – | – | {f['skipped']} | |")
            continue
        out.append(f"| {f.get('position')} | {_f(f.get('intent_match'))} | {_f(f.get('design_fidelity'))} | "
                   f"{_f(f.get('quality'))} | {_cell('; '.join(f.get('missing', [])))} | "
                   f"{_cell('; '.join(f.get('issues', [])))} |")
    if c := kf.get("storyboard"):
        out += ["", "Storyboard continuity: " + ", ".join(
            f"{k.replace('_', ' ')} {_f(c.get(k))}" for k in ("style_consistency", "lighting_consistency",
                                                             "character_consistency", "setting_continuity"))]
        out += [f"- frame {b.get('position')}: {b.get('issue')}" for b in c.get("breaks", [])]
    return out + ["", _details("Judge output JSON", _json(kf))]


def _judge_designs(kind: str):
    items = f"{kind}s"

    def render(found: dict[str, Any]) -> list[str]:
        out = ["", f"**Judge: {items}** (image vs description, same look in every frame)", "",
               f"| {kind} | design match | consistency | frames that drift | issues |", "|---|---|---|---|---|"]
        for d in found.get(items, []):
            if "skipped" in d:
                out.append(f"| {d.get('key')} | – | – | {d['skipped']} | |")
                continue
            drift = "; ".join(f"{c.get('position')}: {c.get('issue') or 'absent'}" for c in d.get("frames", [])
                              if not (c.get("present") and c.get("matches")))
            out.append(f"| {d.get('key')} | {_f(d.get('design_match'))} | {_f(d.get('consistency'))} | "
                       f"{_cell(drift)} | {_cell('; '.join(d.get('issues', [])))} |")
        return out + ["", _details("Judge output JSON", _json(found))]

    return render


_JUDGE_RENDER = {"screenplay": _judge_screenplay, "shot": _judge_shots, "keyframe": _judge_keyframes,
                 "character": _judge_designs("character"), "prop": _judge_designs("prop"),
                 "location": _judge_designs("location")}


# ---------------------------------------------------------------------------------------------------- formatting


def _f(value: Any) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)


def _json(value: Any) -> str:
    return f"```json\n{json.dumps(value, indent=2, ensure_ascii=False, default=str)}\n```"


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str) if value else "–"


def _details(summary: str, body: str) -> str:
    return f"<details><summary>{summary}</summary>\n\n{body}\n\n</details>"


def _cell(text: str, limit: int = 400) -> str:
    text = str(text).replace("|", "\\|").replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "…"


def _link(media: dict[str, Any] | None) -> str:
    return f"[{media['path']}]({media['path']})" if media and media.get("path") else "–"


def _bullets(items: dict[str, Any]) -> list[str]:
    return [f"- **{k}:** {v}" for k, v in items.items() if v not in (None, "", "–")]


def _anchor(case_id: str, repeat: int) -> str:
    return f"{case_id}-{repeat}"


def _time(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%d %H:%M:%S UTC") if value else None


def _parse(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None
