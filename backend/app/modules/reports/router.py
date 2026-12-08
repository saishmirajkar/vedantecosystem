"""Reports API (read-only)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.scope import AccessContext
from app.modules.reports import service

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/portfolio")
def portfolio(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
              db: Session = Depends(get_db)):
    return service.portfolio(db, ctx, project_id)


@router.get("/operations")
def operations(project_id: uuid.UUID | None = None, days: int = Query(30, ge=1, le=365),
               ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.operations(db, ctx, project_id, days)
