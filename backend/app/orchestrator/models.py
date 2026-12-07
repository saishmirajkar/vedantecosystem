"""AI infrastructure tables: agent registry mirror, conversations, messages, execution logs, drafts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin


class Agent(Base, TimestampMixin):
    __tablename__ = "agents"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    department: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | disabled
    required_permission: Mapped[str] = mapped_column(String(64), default="access_ai_command_center")
    roles_allowed: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    is_core_toolset: Mapped[bool] = mapped_column(Boolean, default=False)


class AgentTool(IdMixin, TimestampMixin, Base):
    __tablename__ = "agent_tools"

    agent_key: Mapped[str] = mapped_column(ForeignKey("agents.key"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(16))  # read | draft
    required_permission: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text)


class Conversation(IdMixin, TimestampMixin, Base):
    __tablename__ = "conversations"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    active_unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"))
    active_project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"))
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Message(IdMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (Index("ix_messages_conv_created", "conversation_id", "created_at"),)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    cards: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    agents: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok | partial | error | clarify


class AgentExecutionLog(Base):
    __tablename__ = "agent_execution_logs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    agent_key: Mapped[str] = mapped_column(String(64))
    event: Mapped[str] = mapped_column(String(24), default="tool_call")  # tool_call | llm_call | route | error
    tool_name: Mapped[str | None] = mapped_column(String(100))
    tool_kind: Mapped[str | None] = mapped_column(String(16))
    input_redacted: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    output_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))  # ok | error | denied | invalid
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(64))


class ActionDraft(IdMixin, TimestampMixin, Base):
    __tablename__ = "action_drafts"

    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("conversations.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    agent_key: Mapped[str] = mapped_column(String(64))
    action_type: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    params_hash: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text)
    preview: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result_entity_type: Mapped[str | None] = mapped_column(String(64))
    result_entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
