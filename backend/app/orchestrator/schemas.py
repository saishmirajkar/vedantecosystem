"""AI Command Center API schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: str
    content: str
    cards: list[dict[str, Any]] = []
    agents: list[str] = []
    status: str
    created_at: datetime


class ChatOut(BaseModel):
    conversation_id: uuid.UUID
    message: MessageOut
    agents: list[str]
    status: str
    provider: str
    route_method: str | None = None


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    active_unit_id: uuid.UUID | None
    active_project_id: uuid.UUID | None
    is_archived: bool
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut] = []


class DraftConfirmIn(BaseModel):
    params: dict[str, Any] | None = Field(None, description="Edited parameters; if they differ, a new draft is made")
