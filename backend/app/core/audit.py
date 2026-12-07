"""Audit logging helper. Written in the same transaction as the change it records."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.modules.platform_core.models import AuditLog

_REDACT_KEYS = {"password", "password_hash", "token", "code", "otp", "secret", "token_hash", "code_hash"}


def _clean(v: Any) -> Any:
    if isinstance(v, (uuid.UUID, Decimal)):
        return str(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if isinstance(v, dict):
        return {k: ("[redacted]" if k in _REDACT_KEYS else _clean(x)) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_clean(x) for x in v]
    return v


def audit(db: Session, ctx: Any | None, action: str, entity_type: str, entity_id: Any = None, *,
          project_id: uuid.UUID | None = None, changes: dict[str, Any] | None = None,
          actor_type: str | None = None) -> None:
    actor_id = getattr(ctx, "user_id", None) if ctx is not None else None
    db.add(AuditLog(
        actor_id=actor_id,
        actor_type=actor_type or (getattr(ctx, "actor_type", "user") if ctx is not None else "system"),
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        project_id=project_id,
        changes=_clean(changes) if changes else None,
        request_id=getattr(ctx, "request_id", None) if ctx is not None else None,
    ))


def diff(obj: Any, updates: dict[str, Any]) -> dict[str, Any]:
    """Apply `updates` to `obj` and return {field: [old, new]} for changed fields."""
    changes: dict[str, Any] = {}
    for k, v in updates.items():
        old = getattr(obj, k)
        if old != v:
            changes[k] = [old, v]
            setattr(obj, k, v)
    return changes
