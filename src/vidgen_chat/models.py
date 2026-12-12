"""Chat plugin tables. Own metadata, own migrations; core rows are referenced by id only (no FKs)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, MetaData, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(UTC)


class ChatBase(DeclarativeBase):
    metadata = MetaData()
    type_annotation_map = {uuid.UUID: Uuid(), dict[str, Any]: JSON(), datetime: DateTime(timezone=True)}


class Conversation(ChatBase):
    __tablename__ = "chat_conversations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)  # core user id
    project_id: Mapped[uuid.UUID] = mapped_column(index=True)  # core project id
    video_id: Mapped[uuid.UUID | None] = mapped_column(index=True)  # core video id, set on first brief
    title: Mapped[str] = mapped_column(String(200), default="New video")
    created_at: Mapped[datetime] = mapped_column(default=_now)
    updated_at: Mapped[datetime] = mapped_column(default=_now, onupdate=_now)


class Message(ChatBase):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)  # doubles as stream cursor
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chat_conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant | event
    content: Mapped[str] = mapped_column(Text)
    command: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # core command(s) this message triggered
    core_event_id: Mapped[int | None]  # for event messages: the DomainEvent it came from
    created_at: Mapped[datetime] = mapped_column(default=_now)


class MessageRef(ChatBase):
    __tablename__ = "chat_message_refs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("chat_messages.id"), index=True)
    ref_type: Mapped[str] = mapped_column(String(40))  # pipeline_run | screenplay | review | video
    ref_id: Mapped[str] = mapped_column(String(64), index=True)


class ProjectorCursor(ChatBase):
    """How far the event projector has read the core's event stream, per user."""

    __tablename__ = "chat_projector_cursors"

    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    last_event_id: Mapped[int] = mapped_column(default=0)
