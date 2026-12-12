"""Domain event outbox.

Events are written in the same transaction as the state change, so a consumer never sees an event
for a change that was rolled back. Consumers (SSE, chat projector, CLI) read with an integer cursor.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vidgen.domain import DomainEvent, PipelineRun

log = logging.getLogger(__name__)


class EventTypes:
    RUN_STARTED = "run.started"
    STAGE_STARTED = "stage.started"
    STAGE_COMPLETED = "stage.completed"
    STAGE_PROGRESS = "stage.progress"
    ARTIFACT_READY = "artifact.ready"  # payload: {artifact: character|prop|location|keyframe|clip|video, id, ...}
    REVIEW_REQUESTED = "review.requested"  # payload: {screenplay_id, review, estimated_cost}
    REVIEW_DECIDED = "review.decided"
    VIDEO_READY = "video.ready"
    RUN_SUCCEEDED = "run.succeeded"
    RUN_FAILED = "run.failed"
    RUN_CANCELLED = "run.cancelled"


def publish(
    session: Session,
    type: str,
    *,
    project_id: uuid.UUID,
    video_id: uuid.UUID | None = None,
    run: PipelineRun | None = None,
    payload: dict[str, Any] | None = None,
) -> DomainEvent:
    event = DomainEvent(
        project_id=project_id,
        video_id=video_id or (run.video_id if run else None),
        pipeline_run_id=run.id if run else None,
        client_ref=run.client_ref if run else None,
        type=type,
        payload=_jsonable(payload or {}),
    )
    session.add(event)
    log.info("event %s run=%s %s", type, run.id if run else None, json.dumps(event.payload, default=str))
    return event


def read_since(
    session: Session, cursor: int, *, project_ids: list[uuid.UUID] | None = None, limit: int = 200
) -> list[DomainEvent]:
    stmt = select(DomainEvent).where(DomainEvent.id > cursor).order_by(DomainEvent.id).limit(limit)
    if project_ids is not None:
        stmt = stmt.where(DomainEvent.project_id.in_(project_ids))
    return list(session.scalars(stmt))


def _jsonable(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value") and isinstance(value.value, str):  # StrEnum
        return value.value
    return value
