"""Advances one PipelineRun through its stages until it finishes, fails or reaches a review."""

from __future__ import annotations

import logging
import traceback
import uuid

from vidgen.domain import PipelineRun, Project, RunStatus, Screenplay, ScreenplayStatus, Video
from vidgen.domain.base import utcnow
from vidgen.events import EventTypes, publish
from vidgen.infra.db import session_scope

from . import reviews
from .context import PipelineDeps, StageContext
from .stages import HANDLERS

log = logging.getLogger(__name__)


class PipelineRunner:
    def __init__(self, deps: PipelineDeps):
        self.deps = deps

    async def advance(self, run_id: uuid.UUID) -> RunStatus:
        """Run stages while the run is RUNNING. Returns the status the run ends up in."""
        while True:
            session = self.deps.session_factory()
            try:
                run = session.get(PipelineRun, run_id)
                if run is None or run.status != RunStatus.RUNNING:
                    return run.status if run else RunStatus.FAILED
                stage = run.current_stage
                sp = session.get(Screenplay, run.screenplay_id)
                ctx = StageContext(deps=self.deps, session=session, run=run, project=session.get(Project, run.project_id),
                                   video=session.get(Video, run.video_id), screenplay=sp, stage=stage)
                sp.status = reviews.WORKING_STATUS[stage]
                ctx.publish(EventTypes.STAGE_STARTED)
                session.commit()

                produced = await HANDLERS[stage](ctx)

                run.feedback = {k: v for k, v in (run.feedback or {}).items() if k != stage.value}
                ctx.publish(EventTypes.STAGE_COMPLETED)
                review = reviews.REVIEW_AFTER.get(stage)
                if review in reviews.SKIP_WHEN_NOTHING_NEW and not produced:
                    review = None
                if review is not None:
                    reviews.request_review(session, run, sp, review)  # may auto-approve and move on
                elif (following := reviews.next_stage(stage)) is not None:
                    run.current_stage = following
                else:
                    reviews.finish_run(session, run, sp)
                session.commit()
                if run.status != RunStatus.RUNNING:
                    if run.status == RunStatus.QUEUED:  # auto-approved: keep going in this worker
                        run.status = RunStatus.RUNNING
                        session.commit()
                        continue
                    return run.status
            except Exception as exc:  # noqa: BLE001 - any stage failure fails the run, resumable later
                session.rollback()
                log.exception("pipeline run %s failed", run_id)
                self._fail(run_id, exc)
                return RunStatus.FAILED
            finally:
                session.close()

    def _fail(self, run_id: uuid.UUID, exc: Exception) -> None:
        with session_scope(self.deps.session_factory) as session:
            run = session.get(PipelineRun, run_id)
            run.status, run.finished_at = RunStatus.FAILED, utcnow()
            run.error = f"{type(exc).__name__}: {exc}"
            session.get(Screenplay, run.screenplay_id).status = ScreenplayStatus.FAILED
            publish(session, EventTypes.RUN_FAILED, project_id=run.project_id, run=run, payload={
                "stage": run.current_stage, "error": run.error, "screenplay_id": run.screenplay_id,
                "trace": traceback.format_exception_only(type(exc), exc)[-1].strip(),
            })
