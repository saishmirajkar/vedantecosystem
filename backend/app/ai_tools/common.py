"""Small helpers shared by the department toolsets."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_tools.base import ToolContext, ToolError
from app.core.errors import NotFound
from app.core.utils import local_today
from app.modules.platform_core.service import project_timezone


class NoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StrictIn(BaseModel):
    model_config = ConfigDict(extra="forbid")


def pick(d: dict[str, Any], keys: list[str] | tuple[str, ...]) -> dict[str, Any]:
    return {k: d.get(k) for k in keys if k in d}


def as_uuid(ref: str | uuid.UUID | None) -> uuid.UUID | None:
    if ref is None or isinstance(ref, uuid.UUID):
        return ref
    try:
        return uuid.UUID(str(ref).strip())
    except ValueError:
        return None


def resolve_ref(db: Session, model, ref: str, *, number_col=None) -> uuid.UUID:
    """Turn a record reference the user typed (UUID or human number such as SR-ALPHA-000012) into an id. Scope is
    NOT checked here; the domain service that loads the record checks it (and raises NotFound)."""
    uid = as_uuid(ref)
    if uid is not None:
        return uid
    if number_col is None:
        raise NotFound()
    found = db.execute(select(model.id).where(number_col == ref.strip().upper())).scalar_one_or_none()
    if found is None:
        raise NotFound()
    return found


def today_for(tctx: ToolContext, project_id: uuid.UUID | None = None) -> date:
    pid = project_id or tctx.project_id
    if pid is None:
        unit = tctx.maybe_unit("view_projects")
        pid = unit.project_id if unit else None
    return local_today(project_timezone(tctx.db, pid) if pid else None)


def window(days: int, start: date) -> tuple[date, date]:
    return start, start + timedelta(days=days)


def fmt_dt(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def require_rows(rows: list[Any], what: str) -> None:
    if not rows:
        raise ToolError(f"No {what} found.")
