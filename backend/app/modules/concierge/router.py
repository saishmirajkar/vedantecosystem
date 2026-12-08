"""Lifestyle concierge API (prefix /concierge)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.errors import NotFound
from app.core.idempotency import run_idempotent
from app.core.scope import AccessContext
from app.core.utils import PageParams, paginate
from app.modules.concierge import service
from app.modules.concierge.models import ConciergeRequest
from app.modules.concierge.schemas import (
    ActionIn,
    AssignIn,
    ConfirmIn,
    FulfilIn,
    PartnerIn,
    PartnerOut,
    QuoteAcceptIn,
    QuoteIn,
    QuoteOut,
    RequestIn,
    RequestTypeIn,
    RequestTypeOut,
    RequestTypeUpdate,
)

router = APIRouter(prefix="/concierge", tags=["concierge"])


@router.get("/services")
def list_services(project_id: uuid.UUID | None = None, include_inactive: bool = False,
                  ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_types(db, ctx, project_id, include_inactive)


@router.post("/services", response_model=RequestTypeOut, status_code=201)
def create_service(data: RequestTypeIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_type(db, ctx, data)


@router.patch("/services/{type_id}", response_model=RequestTypeOut)
def update_service(type_id: uuid.UUID, data: RequestTypeUpdate, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return service.update_type(db, ctx, type_id, data)


@router.get("/partners", response_model=list[PartnerOut])
def list_partners(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_partners(db, ctx)


@router.post("/partners", response_model=PartnerOut, status_code=201)
def create_partner(data: PartnerIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_partner(db, ctx, data)


@router.get("/requests")
def list_requests(project_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None, status: str | None = None,
                  page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = service.requests_stmt(db, ctx)
    if project_id:
        stmt = stmt.where(ConciergeRequest.project_id == project_id)
    if unit_id:
        stmt = stmt.where(ConciergeRequest.unit_id == unit_id)
    if status:
        stmt = stmt.where(ConciergeRequest.status == status)
    stmt = stmt.order_by(ConciergeRequest.created_at.desc())
    return paginate(db, stmt, page, lambda r: service.request_out(db, r, service._is_staff(ctx, r)))


@router.post("/requests", status_code=201)
def create_request(data: RequestIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: service.request_detail(db, ctx, service.create_request(db, ctx, data).id))


@router.get("/requests/{request_id}")
def get_request(request_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.request_detail(db, ctx, request_id)


@router.patch("/requests/{request_id}/assign")
def assign_request(request_id: uuid.UUID, data: AssignIn, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    service.assign(db, ctx, request_id, data)
    return service.request_detail(db, ctx, request_id)


@router.post("/requests/{request_id}/fulfil")
def fulfil_request(request_id: uuid.UUID, data: FulfilIn, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    service.fulfil(db, ctx, request_id, data)
    return service.request_detail(db, ctx, request_id)


@router.post("/requests/{request_id}/confirm")
def confirm_request(request_id: uuid.UUID, data: ConfirmIn, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    service.confirm(db, ctx, request_id, data)
    return service.request_detail(db, ctx, request_id)


@router.post("/requests/{request_id}/quotes", response_model=QuoteOut, status_code=201)
def send_quote(request_id: uuid.UUID, data: QuoteIn, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return service.send_quote(db, ctx, request_id, data)


@router.post("/requests/{request_id}/{action}")
def request_action(request_id: uuid.UUID, action: str, data: ActionIn, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    handlers = {"acknowledge": service.acknowledge, "start": service.start, "decline": service.decline,
                "cancel": service.cancel}
    if action not in handlers:
        raise NotFound()
    handlers[action](db, ctx, request_id, data.note)
    return service.request_detail(db, ctx, request_id)


@router.post("/quotes/{quote_id}/accept", response_model=QuoteOut)
def accept_quote(quote_id: uuid.UUID, data: QuoteAcceptIn, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    return service.accept_quote(db, ctx, quote_id, data)


@router.post("/quotes/{quote_id}/decline", response_model=QuoteOut)
def decline_quote(quote_id: uuid.UUID, data: ActionIn, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    return service.decline_quote(db, ctx, quote_id, data.note)
