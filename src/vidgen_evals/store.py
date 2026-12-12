"""Persistence for eval runs and results (the eval plugin's own tables)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from .models import EvalBase, EvalResult, EvalRun


class EvalNotFound(LookupError):
    pass


class EvalStore:
    def __init__(self, database_url: str, *, create_schema: bool = True):
        sqlite = database_url.startswith("sqlite")
        self.engine = create_engine(database_url, connect_args={"check_same_thread": False, "timeout": 30}
                                    if sqlite else {})
        if sqlite:
            @event.listens_for(self.engine, "connect")
            def _pragmas(dbapi_conn, _):  # pragma: no cover - trivial
                dbapi_conn.execute("PRAGMA journal_mode=WAL")
        if create_schema:
            EvalBase.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)

    def close(self) -> None:
        self.engine.dispose()

    # ---- runs and results

    def create_run(self, **fields: Any) -> EvalRun:
        with self.sessions.begin() as s:
            run = EvalRun(**fields)
            s.add(run)
            return run

    def add_result(self, **fields: Any) -> EvalResult:
        with self.sessions.begin() as s:
            result = EvalResult(**fields)
            s.add(result)
            return result

    def finish_run(self, run_id: uuid.UUID, *, status: str, summary: dict[str, Any], error: str | None = None) -> None:
        with self.sessions.begin() as s:
            run = s.get(EvalRun, run_id)
            run.status, run.summary, run.error, run.finished_at = status, summary, error, datetime.now(UTC)

    def runs(self, limit: int = 100) -> list[EvalRun]:
        with self.sessions() as s:
            return list(s.scalars(select(EvalRun).order_by(EvalRun.started_at.desc()).limit(limit)))

    def run(self, run_id: uuid.UUID | str) -> EvalRun:
        with self.sessions() as s:
            as_uuid = _uuid(run_id)
            run = s.get(EvalRun, as_uuid) if as_uuid else None
            if run is None:  # a label, or the start of an id (as the CLI prints them)
                key = str(run_id)
                matches = [r for r in s.scalars(select(EvalRun)) if r.label == key or str(r.id).startswith(key)]
                if len(matches) != 1:
                    raise EvalNotFound(f"no eval run {key!r}" if not matches else f"{key!r} is ambiguous")
                run = matches[0]
            return run

    def results(self, run_id: uuid.UUID) -> list[EvalResult]:
        with self.sessions() as s:
            return list(s.scalars(select(EvalResult).where(EvalResult.eval_run_id == run_id)
                                  .order_by(EvalResult.case_id, EvalResult.repeat)))


def _uuid(value: uuid.UUID | str) -> uuid.UUID | None:
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(value)
    except ValueError:
        return None
