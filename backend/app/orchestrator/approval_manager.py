"""Draft lifecycle: confirm (execute), edit (new draft), cancel, expire.

Execution happens only here, only for the draft's owner, only while the draft is pending and unexpired, with the
stored parameters matching their hash, and with the action's permission re-checked against the confirming user's
current `AccessContext`. The domain service performs its own scope and business checks. The draft id is the
idempotency key: confirming an executed draft again returns the stored result.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.ai_tools.actions import ACTIONS, draft_card, get_action, store_draft
from app.ai_tools.base import ToolError, record_card, to_jsonable
from app.core.audit import audit
from app.core.errors import AppError, Conflict, Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.security import params_hash
from app.core.utils import utcnow
from app.orchestrator.models import ActionDraft, Message

FINAL_OK = ("executed", "pending_approval")


class DraftExpired(Conflict):
    code = "draft_expired"


@dataclass
class ConfirmOutcome:
    draft: ActionDraft
    replacement: ActionDraft | None = None  # set when edited params created a new draft
    error: AppError | None = None


def _load(db: Session, ctx: AccessContext, draft_id: uuid.UUID, *, lock: bool = False) -> ActionDraft:
    stmt = select(ActionDraft).where(ActionDraft.id == draft_id, ActionDraft.user_id == ctx.user_id)
    if lock:
        stmt = stmt.with_for_update()
    draft = db.execute(stmt).scalar_one_or_none()
    if draft is None:
        raise NotFound()
    return draft


def get_draft(db: Session, ctx: AccessContext, draft_id: uuid.UUID) -> ActionDraft:
    draft = _load(db, ctx, draft_id)
    if draft.status == "pending" and draft.expires_at <= utcnow():
        draft.status = "expired"
    return draft


def draft_out(draft: ActionDraft) -> dict[str, Any]:
    out = draft_card(draft)
    spec = ACTIONS.get(draft.action_type)
    if draft.status not in ("pending",):
        out["actions"] = []
    out.update({"result": draft.result, "error": draft.error, "result_entity_type": draft.result_entity_type,
                "result_entity_id": str(draft.result_entity_id) if draft.result_entity_id else None,
                "superseded_by": str(draft.superseded_by) if draft.superseded_by else None,
                "link": spec.link.replace("{id}", str(draft.result_entity_id)) if spec and spec.link and
                draft.result_entity_id else (spec.link if spec and spec.link and "{id}" not in spec.link else None)})
    return out


def _fail(db: Session, ctx: AccessContext, draft: ActionDraft, err: AppError) -> ConfirmOutcome:
    draft.status, draft.error = "failed", err.message
    audit(db, ctx, "ai_draft.failed", "action_draft", draft.id, changes={"action_type": draft.action_type,
                                                                         "error": err.message})
    return ConfirmOutcome(draft, error=err)


def confirm_draft(db: Session, ctx: AccessContext, draft_id: uuid.UUID,
                  params: dict[str, Any] | None = None) -> ConfirmOutcome:
    draft = _load(db, ctx, draft_id, lock=True)
    if draft.status in FINAL_OK:
        return ConfirmOutcome(draft)  # idempotent replay
    if draft.status != "pending":
        raise InvalidTransition(f"This draft is {draft.status}")
    if draft.expires_at <= utcnow():
        draft.status = "expired"
        return ConfirmOutcome(draft, error=DraftExpired("This draft expired. Ask the assistant to prepare it again."))
    spec = get_action(draft.action_type)
    if params is not None and params_hash(to_jsonable(params)) != draft.params_hash:
        return _replace(db, ctx, draft, spec, params)
    if params_hash(draft.params) != draft.params_hash:
        return _fail(db, ctx, draft, Conflict("The draft's parameters do not match what was shown."))
    if not ctx.has_permission_anywhere(spec.permission):
        return _fail(db, ctx, draft, Forbidden())
    try:
        with db.begin_nested():
            ex = spec.execute(db, ctx, draft.params)
    except AppError as e:
        return _fail(db, ctx, draft, e)
    except ToolError as e:
        return _fail(db, ctx, draft, ValidationFailed(str(e)))
    draft.status = ex.status
    draft.result_entity_type, draft.result_entity_id = ex.entity_type, ex.entity_id
    draft.result = to_jsonable({**ex.result, "message": ex.message})
    audit(db, ctx, "ai_draft.confirmed", "action_draft", draft.id,
          changes={"action_type": draft.action_type, "status": ex.status, "entity_type": ex.entity_type,
                   "entity_id": ex.entity_id})
    _record_in_conversation(db, draft, ex.message)
    return ConfirmOutcome(draft)


def _replace(db: Session, ctx: AccessContext, draft: ActionDraft, spec, params: dict[str, Any]) -> ConfirmOutcome:
    """Edited parameters invalidate the confirmation: validate them again and store a NEW pending draft."""
    try:
        prepared = spec.prepare(db, ctx, params)
    except AppError as e:
        return ConfirmOutcome(draft, error=e)
    except ToolError as e:
        return ConfirmOutcome(draft, error=ValidationFailed(str(e)))
    new = store_draft(db, ctx, spec, prepared, conversation_id=draft.conversation_id, agent_key=draft.agent_key)
    draft.status, draft.superseded_by = "superseded", new.id
    return ConfirmOutcome(draft, replacement=new)


def cancel_draft(db: Session, ctx: AccessContext, draft_id: uuid.UUID) -> ActionDraft:
    draft = _load(db, ctx, draft_id, lock=True)
    if draft.status == "cancelled":
        return draft
    if draft.status != "pending":
        raise InvalidTransition(f"This draft is {draft.status}")
    draft.status = "cancelled"
    return draft


def expire_drafts(db: Session) -> int:
    res = db.execute(update(ActionDraft).where(ActionDraft.status == "pending", ActionDraft.expires_at <= utcnow())
                     .values(status="expired"))
    return res.rowcount or 0


def _record_in_conversation(db: Session, draft: ActionDraft, message: str) -> None:
    if draft.conversation_id is None:
        return
    spec = ACTIONS.get(draft.action_type)
    label = "completed" if draft.status == "executed" else "draft"
    title = message or (spec.title if spec else draft.action_type)
    card = record_card(title, {k: v for k, v in (draft.result or {}).items()
                               if k not in ("message", "code", "token", "gate_code", "checkout_url")},
                       label=label, entity_type=draft.result_entity_type, entity_id=draft.result_entity_id,
                       link=draft_out(draft)["link"])
    status_text = "Done" if draft.status == "executed" else "Submitted for approval"
    db.add(Message(conversation_id=draft.conversation_id, role="assistant",
                   content=f"{status_text}: {title}.", cards=[card], agents=[draft.agent_key], status="ok"))
