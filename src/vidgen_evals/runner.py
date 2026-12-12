"""Runs a suite under a configuration.

Every eval run gets an isolated workspace: its own core database and media folder, built with the
configuration's settings and prompt overrides (`build_core(settings, CoreOverrides(prompt_overrides=...))`).
Each case is produced end to end in an auto-approve project (reviews pass without a human), then scored:
static metrics from the core's records, and the LLM judges (screenplay, shot, keyframe, character, prop,
location) for quality.
Cases run one after another so wall-clock times are comparable.

Each result keeps the full trace of its case (every agent call with its input and output JSON, every generation
with its prompt, the pipeline events), and the run writes `report.md` into its workspace (see report.py).
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from vidgen.app import Core, CoreError, CoreOverrides, build_core, dto
from vidgen.config import Settings
from vidgen.llm import LLMClient, LLMImage, make_llm_client

from .definitions import TUNABLE_SETTINGS, Case, EvalConfig, Suite
from .judges import JudgePanel, Production, prompt_checksums
from .metrics import result_metrics, summarize
from .report import write_report
from .settings import EvalSettings
from .store import EvalStore

log = logging.getLogger(__name__)

MAX_IMAGE_BYTES = 4_500_000  # stay under the model's per-image limit; larger images are left out

Progress = Callable[[str], None]


class EvalRunner:
    def __init__(self, store: EvalStore, core_settings: Settings, eval_settings: EvalSettings,
                 judge_llm: LLMClient | None = None):
        self.store = store
        self.core_settings = core_settings
        self.eval_settings = eval_settings
        self.judge_llm = judge_llm or make_llm_client(eval_settings.resolved_judge_backend(core_settings),
                                                      eval_settings.judge_model,
                                                      api_key=core_settings.anthropic_api_key)

    async def run(self, suite: Suite, config: EvalConfig, *, label: str | None = None, repeats: int = 1,
                  case_ids: list[str] | None = None, created_by: str | None = None, judges: list[str] | None = None,
                  progress: Progress | None = None) -> uuid.UUID:
        say = progress or (lambda _msg: None)
        panel = JudgePanel(self.judge_llm, judges if judges is not None else self.eval_settings.judges,
                           self.eval_settings.judge_concurrency)
        cases = [c for c in suite.cases if not case_ids or c.id in case_ids]
        if case_ids and len(cases) != len(set(case_ids)):
            unknown = sorted(set(case_ids) - {c.id for c in cases})
            raise ValueError(f"unknown case ids for suite {suite.name}: {unknown}")
        if repeats < 1:
            raise ValueError("repeats must be at least 1")

        run_id = uuid.uuid4()
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        workspace = (self.eval_settings.workspace_root / f"{stamp}-{str(run_id)[:8]}").resolve()
        workspace.mkdir(parents=True, exist_ok=True)
        settings = self._workspace_settings(config, workspace)
        core = build_core(settings, CoreOverrides(prompt_overrides=config.prompts))
        try:
            snapshot = self._config_snapshot(config, settings, core)
            snapshot["judges"] = {"enabled": panel.enabled, "model": getattr(self.judge_llm, "model", "?"),
                                  "prompts": prompt_checksums()}
            self.store.create_run(id=run_id, label=label or f"{suite.name}/{config.name} {stamp}", suite=suite.name,
                                  suite_checksum=suite.checksum(), config_name=config.name, config=snapshot,
                                  repeats=repeats, workspace=str(workspace), created_by=created_by)
            actor = core.service.login("eval", "eval-runner", "eval-runner@localhost", "Eval runner").id
            rows: list[dict[str, Any]] = []
            for case in cases:
                for repeat in range(repeats):
                    say(f"{case.id} (repeat {repeat + 1}/{repeats})" if repeats > 1 else case.id)
                    fields = await self._run_case(core, actor, case, config, workspace, panel)
                    self.store.add_result(eval_run_id=run_id, case_id=case.id, repeat=repeat,
                                          case=case.model_dump(mode="json"), **fields)
                    rows.append(fields["metrics"])
                    say(f"  {fields['status']}" + (f": {fields['error']}" if fields["error"] else ""))
            summary = summarize(rows)
            self.store.finish_run(run_id, status="done", summary=summary)
            say(f"report: {write_report(self.store, run_id)}")
        except Exception as exc:
            log.exception("eval run failed")
            self.store.finish_run(run_id, status="failed", summary={}, error=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            core.close()
        return run_id

    # ------------------------------------------------------------------ one case

    async def _run_case(self, core: Core, actor: uuid.UUID, case: Case, config: EvalConfig,
                        workspace: Path, panel: JudgePanel) -> dict[str, Any]:
        svc = core.service
        started = time.perf_counter()
        try:
            render = dto.RenderSettings.model_validate({**case.render_settings, **config.render})
            style = dto.StyleGuide.model_validate(case.style_guide)
            project = svc.create_project(actor, f"eval {case.id}", render, style, auto_approve=True)
            video = svc.create_video(actor, project.id, case.id, case.target_duration_s)
            run = svc.submit_brief(actor, video.id, case.brief, client_ref=f"eval:{case.id}")
            await core.run_pending()
            wall = time.perf_counter() - started
            run = svc.get_run(actor, run.id)
            report = svc.run_report(actor, run.id)
            sp = svc.get_screenplay(actor, run.screenplay_id)
        except CoreError as exc:
            return {"status": "failed", "error": f"{type(exc).__name__}: {exc}", "artifacts": {}, "judgements": {},
                    "metrics": {"succeeded": 0.0, "wall_clock_s": round(time.perf_counter() - started, 3)}}

        metrics = result_metrics(case.target_duration_s, run, report, sp, wall)
        judgements: dict[str, Any] = {}
        if sp.shots:  # judge whatever exists, also when the run failed part-way
            production = Production(brief=case.brief, target_duration_s=case.target_duration_s, sp=sp,
                                    image=self._image_loader(svc, actor))
            scores, judgements = await panel.evaluate(production)
            metrics.update(scores)
        succeeded = run.status == "succeeded"
        artifacts = self._artifacts(svc, actor, run, sp, workspace)
        artifacts["trace"] = self._trace(svc, actor, run, report, sp, workspace)
        return {
            "status": "succeeded" if succeeded else "failed",
            "error": None if succeeded else (run.error or f"run ended {run.status} at {run.current_stage}"),
            "metrics": metrics,
            "judgements": judgements,
            "artifacts": artifacts,
        }

    @staticmethod
    def _image_loader(svc, actor: uuid.UUID):
        cache: dict[uuid.UUID, bytes | None] = {}

        def load(media: dto.MediaDTO | None, label: str) -> LLMImage | None:
            if media is None or not media.mime_type.startswith("image/"):
                return None
            if media.id not in cache:
                try:
                    data = svc.media_file(actor, media.id)[1].read_bytes()
                except (CoreError, OSError):
                    data = None
                if data is not None and len(data) > MAX_IMAGE_BYTES:
                    log.warning("image %s is %d bytes; left out of the judge call", media.id, len(data))
                    data = None
                cache[media.id] = data
            data = cache[media.id]
            return LLMImage(data=data, media_type=media.mime_type, label=label) if data else None

        return load

    @staticmethod
    def _rel(svc, actor: uuid.UUID, media_id: uuid.UUID | None, workspace: Path) -> dict[str, Any] | None:
        if media_id is None:
            return None
        try:
            media, path = svc.media_file(actor, media_id)
            return {"path": str(path.resolve().relative_to(workspace)), "mime_type": media.mime_type}
        except (CoreError, ValueError):
            return None

    def _trace(self, svc, actor: uuid.UUID, run: dto.RunDTO, report: dto.RunReport, sp: dto.ScreenplayDTO,
               workspace: Path) -> dict[str, Any]:
        """What happened, in order: every agent call, generation and pipeline event of the case."""
        subjects = {d.id: f"{d.kind} {d.key}" for d in (*sp.characters, *sp.props, *sp.locations)}
        subjects |= {k.id: f"frame {k.position}" for k in sp.keyframes}
        subjects |= {s.id: f"shot {s.position + 1}" for s in sp.shots}
        gens = []
        for g in report.generations:
            row = g.model_dump(mode="json")
            row["subject"] = subjects.get(g.subject_id, g.subject_type)
            row["output"] = self._rel(svc, actor, g.output_media_id, workspace)
            gens.append(row)
        events = svc.events_since(actor, 0, video_id=run.video_id, limit=100_000)
        return {"agent_runs": [a.model_dump(mode="json") for a in report.agent_runs], "generations": gens,
                "events": [e.model_dump(mode="json") for e in events]}

    def _artifacts(self, svc, actor: uuid.UUID, run: dto.RunDTO, sp: dto.ScreenplayDTO,
                   workspace: Path) -> dict[str, Any]:
        def rel(media: dto.MediaDTO | None) -> dict[str, Any] | None:
            return self._rel(svc, actor, media.id if media else None, workspace)

        def design(d: dto.DesignDTO) -> dict[str, Any]:
            return {"key": d.key, "name": d.name, "description": d.description, "image": rel(d.image)}

        return {
            "run_id": str(run.id), "video_id": str(run.video_id), "screenplay_id": str(sp.id),
            "title": sp.title, "logline": sp.logline, "synopsis": sp.synopsis,
            "video": rel(sp.media),
            "characters": [design(d) for d in sp.characters], "props": [design(d) for d in sp.props],
            "locations": [design(d) for d in sp.locations],
            "shots": [{"position": s.position, "description": s.description, "duration_s": s.duration_s,
                       "location": s.location.key if s.location else None,
                       "characters": [c.key for c in s.characters], "props": [c.key for c in s.props],
                       "clip": rel(s.clip)} for s in sp.shots],
            "keyframes": [rel(k.image) for k in sp.keyframes],
        }

    # ------------------------------------------------------------------ configuration

    def _workspace_settings(self, config: EvalConfig, workspace: Path) -> Settings:
        data = self.core_settings.model_dump()
        data.update(config.settings)
        data.update(database_url=f"sqlite:///{workspace / 'core.db'}", media_root=workspace / "media",
                    auto_create_schema=True, web_plugins=[])
        return Settings(**data, _env_file=None)

    @staticmethod
    def _config_snapshot(config: EvalConfig, settings: Settings, core: Core) -> dict[str, Any]:
        """What exactly ran: effective tunable settings and the checksum of every active prompt."""
        return {
            "name": config.name, "description": config.description,
            "settings": {k: getattr(settings, k) for k in sorted(TUNABLE_SETTINGS)},
            "render": config.render,
            "prompt_overrides": sorted(config.prompts),
            "prompts": {p.agent: p.checksum for p in core.service.list_prompts()},
            "prompt_texts": {p.agent: p.body for p in core.service.list_prompts()},
            "models": {"llm": f"{settings.llm_backend}:{settings.llm_model}", "provider": settings.provider_backend},
        }
