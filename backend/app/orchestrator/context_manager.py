"""Conversation context: ownership, active unit/project selection (validated against grants) and history."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import NotFound
from app.core.scope import AccessContext
from app.modules.platform_core.models import Unit
from app.orchestrator.models import Conversation, Message


@dataclass
class ChatContext:
    conversation: Conversation
    unit_id: uuid.UUID | None
    project_id: uuid.UUID | None
    history: list[dict[str, Any]]
    previous_agents: list[str]


def get_conversation(db: Session, ctx: AccessContext, conversation_id: uuid.UUID, *,
                     include_archived: bool = False) -> Conversation:
    conv = db.get(Conversation, conversation_id)
    if conv is None or conv.user_id != ctx.user_id or (conv.is_archived and not include_archived):
        raise NotFound()
    return conv


def resolve_unit(db: Session, ctx: AccessContext, unit_id: uuid.UUID | None) -> Unit | None:
    """A unit the user belongs to, or (staff) a unit they may view. Anything else is 'not found'."""
    if unit_id is None:
        if len(ctx.unit_ids) == 1:
            return db.get(Unit, next(iter(ctx.unit_ids)))
        return None
    unit = db.get(Unit, unit_id)
    if unit is None:
        raise NotFound()
    if unit.id in ctx.unit_ids or ctx.can("view_units", project_id=unit.project_id, tower_id=unit.tower_id,
                                          unit_id=unit.id):
        return unit
    raise NotFound()


def resolve_project(db: Session, ctx: AccessContext, project_id: uuid.UUID | None, unit: Unit | None
                    ) -> uuid.UUID | None:
    if unit is not None:
        return unit.project_id
    if project_id is None:
        members = ctx.member_project_ids
        return next(iter(members)) if len(members) == 1 and not ctx.is_company_wide else None
    if ctx.is_company_wide or project_id in ctx.member_project_ids:
        return project_id
    raise NotFound()


def history(db: Session, conv: Conversation) -> tuple[list[dict[str, Any]], list[str]]:
    """Last N turns as plain text (alternating user/assistant, starting with user) and the last agents used."""
    turns = get_settings().ai_history_turns
    rows = list(db.execute(select(Message).where(Message.conversation_id == conv.id)
                           .order_by(Message.created_at.desc()).limit(turns * 2)).scalars())[::-1]
    out: list[dict[str, Any]] = []
    for m in rows:
        role = "user" if m.role == "user" else "assistant"
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n" + m.content
        else:
            out.append({"role": role, "content": m.content})
    while out and out[0]["role"] != "user":
        out.pop(0)
    if out and out[-1]["role"] == "user":  # an unanswered user turn; the new message follows it
        out.append({"role": "assistant", "content": "(no reply)"})
    previous = next((m.agents for m in reversed(rows) if m.role == "assistant" and m.agents), [])
    return out, list(previous or [])


def open_context(db: Session, ctx: AccessContext, *, conversation_id: uuid.UUID | None, unit_id: uuid.UUID | None,
                 project_id: uuid.UUID | None, first_message: str) -> ChatContext:
    if conversation_id:
        conv = get_conversation(db, ctx, conversation_id)
        if unit_id:
            unit = resolve_unit(db, ctx, unit_id)
        else:  # the stored selection may no longer be valid (moved out, role ended)
            try:
                unit = resolve_unit(db, ctx, conv.active_unit_id)
            except NotFound:
                unit = resolve_unit(db, ctx, None)
    else:
        unit = resolve_unit(db, ctx, unit_id)
        title = " ".join(first_message.split())[:80] or "New conversation"
        conv = Conversation(user_id=ctx.user_id, title=title)
        db.add(conv)
    pid = resolve_project(db, ctx, project_id or (conv.active_project_id if conversation_id else None), unit)
    conv.active_unit_id = unit.id if unit else None
    conv.active_project_id = pid
    db.flush()
    hist, previous = history(db, conv)
    return ChatContext(conv, conv.active_unit_id, pid, hist, previous)
