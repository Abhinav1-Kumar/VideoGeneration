"""Stage order, the four reviews and run state transitions. Shared by the runner and the core service.

There is no approval table: the screenplay version's status says which review is open, and the run waits
as waiting_for_human. Approving moves on to the next stage; requesting changes re-runs the stage with the
comment as feedback.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from vidgen.domain import PipelineRun, Project, Review, RunStatus, Screenplay, ScreenplayStatus, Stage, Video
from vidgen.domain.base import utcnow
from vidgen.events import EventTypes, publish

STAGES: list[Stage] = [Stage.SCREENPLAY, Stage.DESIGNS, Stage.KEYFRAMES, Stage.CLIPS, Stage.ASSEMBLY]
REVIEW_AFTER: dict[Stage, Review] = {
    Stage.SCREENPLAY: Review.SCREENPLAY, Stage.DESIGNS: Review.DESIGNS, Stage.KEYFRAMES: Review.KEYFRAMES,
    Stage.ASSEMBLY: Review.FINAL,
}
# The stage a "request changes" re-runs. At the final review that means re-animating the clips.
STAGE_TO_REDO: dict[Review, Stage] = {
    Review.SCREENPLAY: Stage.SCREENPLAY, Review.DESIGNS: Stage.DESIGNS, Review.KEYFRAMES: Stage.KEYFRAMES,
    Review.FINAL: Stage.CLIPS,
}
# These reviews only open when their stage made something new (e.g. not for a change that redoes one clip).
SKIP_WHEN_NOTHING_NEW = {Review.DESIGNS, Review.KEYFRAMES}

WORKING_STATUS: dict[Stage, ScreenplayStatus] = {
    Stage.SCREENPLAY: ScreenplayStatus.WRITING, Stage.DESIGNS: ScreenplayStatus.DESIGNING,
    Stage.KEYFRAMES: ScreenplayStatus.KEYFRAMING, Stage.CLIPS: ScreenplayStatus.ANIMATING,
    Stage.ASSEMBLY: ScreenplayStatus.ASSEMBLING,
}
REVIEW_STATUS: dict[Review, ScreenplayStatus] = {
    Review.SCREENPLAY: ScreenplayStatus.SCREENPLAY_REVIEW, Review.DESIGNS: ScreenplayStatus.DESIGN_REVIEW,
    Review.KEYFRAMES: ScreenplayStatus.KEYFRAME_REVIEW, Review.FINAL: ScreenplayStatus.FINAL_REVIEW,
}
REVIEW_OF_STATUS: dict[ScreenplayStatus, Review] = {v: k for k, v in REVIEW_STATUS.items()}


def open_review(sp: Screenplay) -> Review | None:
    return REVIEW_OF_STATUS.get(sp.status)


def next_stage(stage: Stage) -> Stage | None:
    i = STAGES.index(stage)
    return STAGES[i + 1] if i + 1 < len(STAGES) else None


def request_review(session: Session, run: PipelineRun, sp: Screenplay, review: Review) -> None:
    """Open `review`; with auto-approve it passes at once and the run moves on."""
    if session.get(Project, run.project_id).auto_approve:
        approve(session, run, sp, review, comment="auto-approved")
        return
    run.status = RunStatus.WAITING_FOR_HUMAN
    sp.status = REVIEW_STATUS[review]
    publish(session, EventTypes.REVIEW_REQUESTED, project_id=run.project_id, run=run, payload={
        "screenplay_id": sp.id, "review": review, "estimated_cost": run.est_cost})


def approve(session: Session, run: PipelineRun, sp: Screenplay, review: Review, comment: str | None = None) -> None:
    publish(session, EventTypes.REVIEW_DECIDED, project_id=run.project_id, run=run, payload={
        "screenplay_id": sp.id, "review": review, "decision": "approved", "comment": comment})
    following = next_stage(_stage_of(review))
    if following is None:
        finish_run(session, run, sp)
    else:
        run.current_stage, run.status = following, RunStatus.QUEUED


def request_changes(session: Session, run: PipelineRun, sp: Screenplay, review: Review, comment: str) -> None:
    publish(session, EventTypes.REVIEW_DECIDED, project_id=run.project_id, run=run, payload={
        "screenplay_id": sp.id, "review": review, "decision": "changes_requested", "comment": comment})
    stage = STAGE_TO_REDO[review]
    run.feedback = {**(run.feedback or {}), stage.value: comment}
    rerun(run, stage)


def rerun(run: PipelineRun, stage: Stage) -> None:
    run.current_stage, run.status = stage, RunStatus.QUEUED


def finish_run(session: Session, run: PipelineRun, sp: Screenplay) -> None:
    sp.status = ScreenplayStatus.READY
    session.get(Video, sp.video_id).current_screenplay_id = sp.id
    run.status, run.finished_at = RunStatus.SUCCEEDED, utcnow()
    publish(session, EventTypes.VIDEO_READY, project_id=run.project_id, run=run,
            payload={"screenplay_id": sp.id, "media_id": sp.final_media_id})
    publish(session, EventTypes.RUN_SUCCEEDED, project_id=run.project_id, run=run,
            payload={"actual_cost": run.actual_cost})


def _stage_of(review: Review) -> Stage:
    return next(s for s, r in REVIEW_AFTER.items() if r == review)
