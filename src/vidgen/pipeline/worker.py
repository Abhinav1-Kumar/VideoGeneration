"""Claims queued runs from the database and advances them.

- CLI: `await worker.run_until_idle()` after each command (runs inline until every run stops at a
  review or finishes).
- Web host: `await worker.run_forever(stop)` as a background task.

Claiming is an atomic UPDATE ... WHERE status='queued', so several workers can share one database.
A Temporal/Inngest implementation could replace this class without touching the stages.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from sqlalchemy import select, update

from vidgen.domain import PipelineRun, RunStatus
from vidgen.infra.db import session_scope

from .runner import PipelineRunner

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, runner: PipelineRunner, poll_interval_s: float = 1.0):
        self.runner = runner
        self.session_factory = runner.deps.session_factory
        self.poll_interval_s = poll_interval_s

    def claim_next(self) -> uuid.UUID | None:
        with session_scope(self.session_factory) as session:
            candidates = session.scalars(
                select(PipelineRun.id).where(PipelineRun.status == RunStatus.QUEUED)
                .order_by(PipelineRun.updated_at).limit(5)).all()
            for run_id in candidates:
                claimed = session.execute(
                    update(PipelineRun).where(PipelineRun.id == run_id, PipelineRun.status == RunStatus.QUEUED)
                    .values(status=RunStatus.RUNNING)).rowcount
                if claimed:
                    return run_id
        return None

    def recover_stale(self) -> int:
        """Re-queue runs left RUNNING by a crashed process. Call once at startup."""
        with session_scope(self.session_factory) as session:
            return session.execute(update(PipelineRun).where(PipelineRun.status == RunStatus.RUNNING)
                                   .values(status=RunStatus.QUEUED)).rowcount

    async def run_until_idle(self) -> int:
        processed = 0
        while (run_id := self.claim_next()) is not None:
            await self.runner.advance(run_id)
            processed += 1
        return processed

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.run_until_idle()
            except Exception:  # noqa: BLE001 - keep the worker alive
                log.exception("worker loop error")
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.poll_interval_s)
            except TimeoutError:
                pass
