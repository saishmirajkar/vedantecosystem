"""Essential services API (prefix /services)."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.errors import NotFound, _body
from app.core.idempotency import run_idempotent
from app.core.scope import AccessContext
from app.core.utils import PageParams, paginate
from app.modules.essential_services import service
from app.modules.essential_services.models import ServiceCategory, ServiceOrder, ServiceSubscription
from app.modules.essential_services.schemas import (
    AssignmentIn,
    CatalogItemIn,
    CatalogItemUpdate,
    CategoryOut,
    ConfirmIn,
    OrderIn,
    OrderTransitionIn,
    PauseIn,
    ProofIn,
    ProviderIn,
    ProviderOut,
    ProviderUpdate,
    SkipIn,
    SubscriptionIn,
    SubscriptionUpdate,
)

router = APIRouter(prefix="/services", tags=["essential_services"])


# ------------------------------------------------------------------ catalog
@router.get("/categories", response_model=list[CategoryOut])
def list_categories(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    service.ensure_categories(db)
    return db.execute(select(ServiceCategory).where(ServiceCategory.is_active.is_(True))
                      .order_by(ServiceCategory.name)).scalars().all()


@router.get("/catalog")
def list_catalog(project_id: uuid.UUID | None = None, category: str | None = None, q: str | None = None,
                 ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return [service.catalog_item_out(i) for i in service.catalog(db, ctx, project_id, category, q)]


@router.post("/catalog", status_code=201)
def create_catalog_item(data: CatalogItemIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.catalog_item_out(service.create_catalog_item(db, ctx, data))


@router.patch("/catalog/{item_id}")
def update_catalog_item(item_id: uuid.UUID, data: CatalogItemUpdate, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    return service.catalog_item_out(service.update_catalog_item(db, ctx, item_id, data))


@router.get("/providers", response_model=list[ProviderOut])
def list_providers(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return service.list_providers(db, ctx, project_id)


@router.post("/providers", response_model=ProviderOut, status_code=201)
def create_provider(data: ProviderIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_provider(db, ctx, data)


@router.patch("/providers/{provider_id}", response_model=ProviderOut)
def update_provider(provider_id: uuid.UUID, data: ProviderUpdate, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    return service.update_provider(db, ctx, provider_id, data)


@router.post("/providers/{provider_id}/assignments", status_code=201)
def assign_provider(provider_id: uuid.UUID, data: AssignmentIn, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    a = service.assign_provider(db, ctx, provider_id, data)
    return {"id": a.id, "provider_id": a.provider_id, "project_id": a.project_id, "category_id": a.category_id,
            "is_active": a.is_active}


@router.get("/slots")
def list_slots(project_id: uuid.UUID, provider_id: uuid.UUID, date: date = Query(...),
               catalog_item_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return service.available_slots(db, ctx, project_id, provider_id, date, catalog_item_id)


# ------------------------------------------------------------------ orders
@router.get("/orders")
def list_orders(project_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None, status: str | None = None,
                date_from: date | None = None, date_to: date | None = None, page: PageParams = Depends(),
                ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = service.orders_stmt(db, ctx)
    if project_id:
        stmt = stmt.where(ServiceOrder.project_id == project_id)
    if unit_id:
        stmt = stmt.where(ServiceOrder.unit_id == unit_id)
    if status:
        stmt = stmt.where(ServiceOrder.status == status)
    if date_from:
        stmt = stmt.where(ServiceOrder.scheduled_date >= date_from)
    if date_to:
        stmt = stmt.where(ServiceOrder.scheduled_date <= date_to)
    stmt = stmt.order_by(ServiceOrder.scheduled_date.desc(), ServiceOrder.created_at.desc())
    return paginate(db, stmt, page, lambda o: service.order_out(db, o))


@router.post("/orders", status_code=201)
def create_order(data: OrderIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: service.order_out(db, service.create_order(db, ctx, data)))


@router.get("/orders/{order_id}")
def get_order(order_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    o = db.execute(service.orders_stmt(db, ctx).where(ServiceOrder.id == order_id)).scalar_one_or_none()
    if o is None:
        raise NotFound()
    return service.order_out(db, o)


@router.post("/orders/{order_id}/transition")
def transition_order(order_id: uuid.UUID, data: OrderTransitionIn, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return service.order_out(db, service.transition_order(db, ctx, order_id, data))


@router.post("/orders/{order_id}/proof")
def record_proof(order_id: uuid.UUID, data: ProofIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    o = service.record_proof(db, ctx, order_id, data)
    if o is None:  # wrong code: returned (not raised) so the failed attempt is committed and counted
        return JSONResponse(status_code=422, content=_body(request, "invalid_otp", "Incorrect delivery code"))
    return service.order_out(db, o)


@router.post("/orders/{order_id}/confirm")
def confirm_order(order_id: uuid.UUID, data: ConfirmIn, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    return service.order_out(db, service.confirm_order(db, ctx, order_id, data))


@router.get("/day-sheet")
def day_sheet(project_id: uuid.UUID, date: date = Query(...), provider_id: uuid.UUID | None = None,
              ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.day_sheet(db, ctx, project_id, date, provider_id)


# ------------------------------------------------------------------ subscriptions
@router.get("/subscriptions")
def list_subscriptions(project_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None,
                       status: str | None = None, ctx: AccessContext = Depends(get_ctx),
                       db: Session = Depends(get_db)):
    stmt = service.subscriptions_stmt(db, ctx)
    if project_id:
        stmt = stmt.where(ServiceSubscription.project_id == project_id)
    if unit_id:
        stmt = stmt.where(ServiceSubscription.unit_id == unit_id)
    if status:
        stmt = stmt.where(ServiceSubscription.status == status)
    rows = db.execute(stmt.order_by(ServiceSubscription.created_at.desc()).limit(500)).scalars()
    return [service.subscription_out(db, s) for s in rows]


@router.post("/subscriptions", status_code=201)
def create_subscription(data: SubscriptionIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: service.subscription_out(db, service.create_subscription(db, ctx, data)))


@router.post("/subscriptions/generate")
def generate_subscriptions(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx),
                           db: Session = Depends(get_db)):
    ctx.require("manage_service_catalog", project_id=project_id, visible_perm="view_projects")
    return service.generate_all(db, project_id)


@router.patch("/subscriptions/{sub_id}")
def update_subscription(sub_id: uuid.UUID, data: SubscriptionUpdate, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    return service.subscription_out(db, service.update_subscription(db, ctx, sub_id, data))


@router.post("/subscriptions/{sub_id}/skip")
def skip_delivery(sub_id: uuid.UUID, data: SkipIn, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    sub = service.pause_subscription(db, ctx, sub_id, "skip", PauseIn(start_date=data.date))
    return service.subscription_out(db, sub)


@router.post("/subscriptions/{sub_id}/vacation")
def vacation(sub_id: uuid.UUID, data: PauseIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.subscription_out(db, service.pause_subscription(db, ctx, sub_id, "vacation", data))


@router.post("/subscriptions/{sub_id}/pause")
def pause(sub_id: uuid.UUID, data: PauseIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.subscription_out(db, service.pause_subscription(db, ctx, sub_id, "pause", data))


@router.post("/subscriptions/{sub_id}/resume")
def resume(sub_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.subscription_out(db, service.resume_subscription(db, ctx, sub_id))


@router.post("/subscriptions/{sub_id}/cancel")
def cancel(sub_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.subscription_out(db, service.cancel_subscription(db, ctx, sub_id))
