"""Action registry: what a confirmed draft does.

Each `ActionSpec` pairs a `prepare` step (validate and normalise the parameters with the domain schema, compute what
the user must see before confirming — fees, totals, dates) with an `execute` step that calls the domain service with
the confirming user's own `AccessContext`. DRAFT tools call `create_draft`; only
`orchestrator.approval_manager.confirm_draft` calls `execute`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.ai_tools.base import ToolContext, ToolError, ToolResult, to_jsonable
from app.core.config import get_settings
from app.core.scope import AccessContext
from app.core.security import params_hash
from app.core.utils import utcnow
from app.orchestrator.models import ActionDraft


@dataclass
class Prepared:
    params: dict[str, Any]  # canonical, JSON-serialisable parameters; their hash binds the confirmation
    summary: str  # one line the user confirms ("Book Clubhouse on 12 Dec, 18:00-19:00 for ₹500")
    preview: dict[str, Any] = field(default_factory=dict)  # fields shown on the draft card


@dataclass
class Executed:
    entity_type: str
    entity_id: uuid.UUID | None
    result: dict[str, Any]
    status: str = "executed"  # executed | pending_approval
    message: str = ""


@dataclass
class ActionSpec:
    action_type: str
    agent_key: str
    permission: str
    title: str
    prepare: Callable[[Session, AccessContext, dict[str, Any]], Prepared]
    execute: Callable[[Session, AccessContext, dict[str, Any]], Executed]
    link: str | None = None  # UI route for the resulting record, "{id}" substituted


ACTIONS: dict[str, ActionSpec] = {}


def register_action(spec: ActionSpec) -> ActionSpec:
    if spec.action_type in ACTIONS and ACTIONS[spec.action_type] is not spec:
        raise ValueError(f"Duplicate action type {spec.action_type}")
    ACTIONS[spec.action_type] = spec
    return spec


def get_action(action_type: str) -> ActionSpec:
    spec = ACTIONS.get(action_type)
    if spec is None:
        raise ToolError(f"Unknown action {action_type}")
    return spec


def store_draft(db: Session, ctx: AccessContext, spec: ActionSpec, prepared: Prepared, *,
                conversation_id: uuid.UUID | None, agent_key: str) -> ActionDraft:
    params = to_jsonable(prepared.params)
    draft = ActionDraft(
        conversation_id=conversation_id, user_id=ctx.user_id, agent_key=agent_key, action_type=spec.action_type,
        params=params, params_hash=params_hash(params), summary=prepared.summary,
        preview=to_jsonable(prepared.preview), status="pending",
        expires_at=utcnow() + timedelta(minutes=get_settings().ai_draft_ttl_minutes))
    db.add(draft)
    db.flush()
    return draft


def draft_card(draft: ActionDraft) -> dict[str, Any]:
    spec = ACTIONS.get(draft.action_type)
    return {
        "type": "draft", "label": "draft", "draft_id": str(draft.id), "action_type": draft.action_type,
        "title": spec.title if spec else draft.action_type, "summary": draft.summary, "preview": draft.preview,
        "params": draft.params, "params_hash": draft.params_hash, "status": draft.status,
        "expires_at": draft.expires_at.isoformat(), "actions": ["confirm", "edit", "cancel"],
    }


def create_draft(tctx: ToolContext, action_type: str, params: dict[str, Any]) -> ToolResult:
    """Validate and store a draft. Nothing in the domain changes until the user confirms."""
    spec = get_action(action_type)
    if not tctx.access.has_permission_anywhere(spec.permission):
        raise ToolError("The user's role does not allow this action.")
    prepared = spec.prepare(tctx.db, tctx.access, params)
    draft = store_draft(tctx.db, tctx.access, spec, prepared, conversation_id=tctx.conversation_id,
                        agent_key=tctx.agent_key)
    tctx.drafts.append(draft)
    return ToolResult(
        ok=True, label="draft",
        summary=f"Draft prepared, NOT yet done: {prepared.summary}. The user must press Confirm on the draft card; "
                f"it expires in {get_settings().ai_draft_ttl_minutes} minutes.",
        data={"draft_id": str(draft.id), "status": "awaiting_user_confirmation", "summary": prepared.summary,
              "preview": draft.preview},
        cards=[draft_card(draft)])
