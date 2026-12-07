"""In-app notifications and per-user delivery preferences."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin, TimestampMixin


class Notification(IdMixin, TimestampMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (Index("ix_notifications_user_unread", "user_id", "read_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id"), index=True)
    category: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(String(255))
    priority: Mapped[str] = mapped_column(String(16), default="normal")  # normal | high | urgent
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    channels_sent: Mapped[list[str]] = mapped_column(ARRAY(String(16)), default=list)
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[uuid.UUID | None] = mapped_column()


class NotificationPreference(IdMixin, TimestampMixin, Base):
    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), unique=True)
    #: {category: ["in_app", "email", "sms", "whatsapp", "push"]}; in_app is always on
    channels: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    quiet_hours_start: Mapped[str | None] = mapped_column(String(5))  # "22:00"
    quiet_hours_end: Mapped[str | None] = mapped_column(String(5))  # "07:00"
