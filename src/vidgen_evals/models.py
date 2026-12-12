"""Eval tables. Own metadata and migrations (migrations/evals); no foreign keys into core tables.

Suites and configurations live in version-controlled JSON files, so the tables only record what was run
(with a snapshot of the case and configuration) and what came out.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, MetaData, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(UTC)


class EvalBase(DeclarativeBase):
    metadata = MetaData()
    type_annotation_map = {uuid.UUID: Uuid(), dict[str, Any]: JSON(), list[Any]: JSON(),
                           datetime: DateTime(timezone=True)}


class EvalRun(EvalBase):
    """One suite run with one configuration."""

    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    label: Mapped[str] = mapped_column(String(200))
    suite: Mapped[str] = mapped_column(String(100))
    suite_checksum: Mapped[str] = mapped_column(String(64))
    config_name: Mapped[str] = mapped_column(String(100))
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)  # snapshot, incl. prompt checksums and models
    repeats: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | done | failed
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict[str, Any]] = mapped_column(default=dict)  # aggregated metrics
    workspace: Mapped[str] = mapped_column(String(1000))  # isolated core database + media of this run
    created_by: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(default=_now)
    finished_at: Mapped[datetime | None]


class EvalResult(EvalBase):
    """One case (one repeat) of a run: metrics, judge scores and pointers to the produced media."""

    __tablename__ = "eval_results"
    __table_args__ = (UniqueConstraint("eval_run_id", "case_id", "repeat"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    eval_run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_runs.id"), index=True)
    case_id: Mapped[str] = mapped_column(String(100), index=True)
    repeat: Mapped[int] = mapped_column(Integer, default=0)
    case: Mapped[dict[str, Any]] = mapped_column(default=dict)  # snapshot of the case definition
    status: Mapped[str] = mapped_column(String(20))  # succeeded | failed
    error: Mapped[str | None] = mapped_column(Text)
    metrics: Mapped[dict[str, Any]] = mapped_column(default=dict)
    artifacts: Mapped[dict[str, Any]] = mapped_column(default=dict)  # title, shots, media paths, core ids
    # LLM judge findings, per judge: screenplay, shot (per shot), keyframe (per frame + storyboard),
    # character / prop / location (per design and frame)
    judgements: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=_now)

