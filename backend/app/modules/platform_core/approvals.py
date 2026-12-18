"""Generic human-approval engine.

A domain service calls `request_approval(...)` with an action type and exact parameters. An authorised person
(holding the handler's permission over the approval's project, and not the requester) approves or rejects. On
approval the params hash is re-verified and the registered handler executes the action; the outcome is recorded.
Nothing executes because an AI recommended it — only through this engine or the requester's own confirmation.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import AppError, Conflict, Forbidden, InvalidTransition, NotFound
from app.core.scope import AccessContext
from app.core.security import params_hash
from app.core.utils import utcnow
from app.modules.notifications.service import notify
from app.modules.platform_core.models import ActionApproval
from app.modules.platform_core.recipients import users_with_permission


@dataclass
class ApprovalHandler:
    action_type: str
    execute: Callable[[Session, AccessContext, ActionApproval], dict[str, Any]]
    on_reject: Callable[[Session, AccessContext, ActionApproval], None] | None = None
    allow_self_approval: bool = False


_HANDLERS: dict[str, ApprovalHandler] = {}


def register_handler(handler: ApprovalHandler) -> None:
    _HANDLERS[handler.action_type] = handler


def get_handler(action_type: str) -> ApprovalHandler:
    if action_type not in _HANDLERS:
        raise AppError(f"No approval handler for {action_type}", code="no_handler", status_code=500)
    return _HANDLERS[action_type]


def request_approval(db: Session, ctx: AccessContext | None, *, action_type: str, title: str, params: dict[str, Any],
                     required_permission: str, project_id: uuid.UUID | None, unit_id: uuid.UUID | None = None,
                     entity_type: str | None = None, entity_id: uuid.UUID | None = None,
                     amount: Decimal | None = None, expires_in_hours: int = 72,
                     approver_user_id: uuid.UUID | None = None) -> ActionApproval:
    get_handler(action_type)
    approval = ActionApproval(
        action_type=action_type, title=title, params=params, params_hash=params_hash(params),
        project_id=project_id, unit_id=unit_id, requested_by=getattr(ctx, "user_id", None),
        required_permission=required_permission, entity_type=entity_type, entity_id=entity_id, amount=amount,
        expires_at=utcnow() + timedelta(hours=expires_in_hours), approver_user_id=approver_user_id,
    )
    db.add(approval)
    db.flush()
    audit(db, ctx, "approval.requested", "action_approval", approval.id, project_id=project_id,
          changes={"action_type": action_type, "title": title, "amount": amount})
    if approver_user_id:
        recipients = [approver_user_id]
    else:
        recipients = users_with_permission(db, required_permission, project_id=project_id, unit_id=unit_id)
    recipients = [u for u in recipients if u != getattr(ctx, "user_id", None)]
    notify(db, recipients, title=f"Approval needed: {title}", category="approval", project_id=project_id,
           link=f"/approvals/{approval.id}", priority="high", entity_type="action_approval", entity_id=approval.id)
    return approval


def can_decide(ctx: AccessContext, a: ActionApproval) -> bool:
    if a.approver_user_id:
        return a.approver_user_id == ctx.user_id
    return ctx.can(a.required_permission, project_id=a.project_id, unit_id=a.unit_id) or ctx.can(
        a.required_permission, project_id=a.project_id)


def visible_clause(ctx: AccessContext):
    """Approvals the user may see: ones they requested, are named on, or can decide."""
    conds = [ActionApproval.requested_by == ctx.user_id, ActionApproval.approver_user_id == ctx.user_id]
    for perm in sorted(ctx.permissions):
        sf = ctx.scope_for(perm)
        if sf.all:
            conds.append(and_(ActionApproval.required_permission == perm, ActionApproval.approver_user_id.is_(None)))
        elif sf.project_ids:
            conds.append(and_(ActionApproval.required_permission == perm, ActionApproval.approver_user_id.is_(None),
                              ActionApproval.project_id.in_(sf.project_ids)))
    return or_(*conds)


def decide(db: Session, ctx: AccessContext, approval_id: uuid.UUID, *, approve: bool, note: str | None = None,
           expected_hash: str | None = None) -> ActionApproval:
    a = db.execute(select(ActionApproval).where(ActionApproval.id == approval_id).with_for_update()).scalar_one_or_none()
    if a is None:
        raise NotFound()
    if not can_decide(ctx, a):
        if a.requested_by == ctx.user_id:
            raise Forbidden("You cannot approve your own request")
        raise NotFound()
    handler = get_handler(a.action_type)
    if a.status != "pending":
        raise InvalidTransition(f"Approval is already {a.status}")
    if a.requested_by == ctx.user_id and not handler.allow_self_approval:
        raise Forbidden("You cannot approve your own request")
    if a.expires_at and a.expires_at < utcnow():
        a.status = "expired"
        db.flush()
        raise Conflict("This approval request has expired", code="approval_expired")
    if params_hash(a.params) != a.params_hash or (expected_hash and expected_hash != a.params_hash):
        raise Conflict("Approval parameters changed; a new approval is required", code="approval_params_changed")
    a.decided_by, a.decided_at, a.decision_note = ctx.user_id, utcnow(), note
    if not approve:
        a.status = "rejected"
        if handler.on_reject:
            handler.on_reject(db, ctx, a)
        audit(db, ctx, "approval.rejected", "action_approval", a.id, project_id=a.project_id, changes={"note": note})
        notify(db, [a.requested_by], title=f"Rejected: {a.title}", body=note, category="approval",
               project_id=a.project_id, link=f"/approvals/{a.id}", entity_type="action_approval", entity_id=a.id)
        db.flush()
        return a
    a.status = "approved"
    try:
        with db.begin_nested():
            result = handler.execute(db, ctx, a)
        a.status = "executed"
        a.execution_result = result
    except AppError as e:
        a.status = "failed"
        a.execution_result = {"error": e.message, "code": e.code}
    audit(db, ctx, f"approval.{a.status}", "action_approval", a.id, project_id=a.project_id,
          changes={"note": note, "result": a.execution_result})
    notify(db, [a.requested_by], title=f"Approved: {a.title}" if a.status == "executed" else f"Approval failed: {a.title}",
           body=note, category="approval", project_id=a.project_id, link=f"/approvals/{a.id}",
           entity_type="action_approval", entity_id=a.id)
    db.flush()
    return a


def expire_stale(db: Session) -> int:
    rows = db.execute(select(ActionApproval).where(ActionApproval.status == "pending",
                                                   ActionApproval.expires_at < utcnow())).scalars().all()
    for a in rows:
        a.status = "expired"
        handler = _HANDLERS.get(a.action_type)
        if handler and handler.on_reject:
            handler.on_reject(db, None, a)  # type: ignore[arg-type]
    db.flush()
    return len(rows)
