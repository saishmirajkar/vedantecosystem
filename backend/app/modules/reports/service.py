"""Read-only operational and portfolio reports, computed from records in the caller's scope (labelled "calculated"
in the UI). No report writes anything."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import extract, func, select
from sqlalchemy.orm import Session

from app.core.errors import Forbidden
from app.core.scope import AccessContext
from app.core.utils import money, utcnow
from app.modules.billing.models import Invoice, Payment
from app.modules.billing.service import collections_summary
from app.modules.community.models import AmenityBooking, CommunityIncident
from app.modules.concierge.models import ConciergeRequest
from app.modules.essential_services.models import ServiceOrder
from app.modules.platform_core.models import Project, Unit
from app.modules.property.models import ServiceRequest, TicketCategory, WorkOrder
from app.modules.property.service import SR_OPEN, WO_ACTIVE

PERMS = ("view_portfolio_analytics", "view_reports")


# Unit.status values set by occupancy_service when someone lives in the unit.
OCCUPIED_STATUSES = ("owner_occupied", "tenanted")


def _projects(db: Session, ctx: AccessContext, project_id: uuid.UUID | None) -> list[Project]:
    perm = next((p for p in PERMS if ctx.has_permission_anywhere(p)), None)
    if perm is None:
        raise Forbidden()
    if project_id:
        ctx.require(perm, project_id=project_id, visible_perm="view_projects")
        return [db.get(Project, project_id)]
    allowed = ctx.project_ids_for(perm)
    stmt = select(Project).order_by(Project.name)
    if allowed is not None:
        stmt = stmt.where(Project.id.in_(allowed))
    return list(db.execute(stmt).scalars())


def _project_kpis(db: Session, ctx: AccessContext, p: Project, since, today: date) -> dict[str, Any]:
    sr = ServiceRequest
    open_srs = db.execute(select(func.count()).where(sr.project_id == p.id, sr.status.in_(SR_OPEN))).scalar_one()
    breached = db.execute(select(func.count()).where(sr.project_id == p.id, sr.status.in_(SR_OPEN),
                                                     sr.resolution_breached.is_(True))).scalar_one()
    resolved = db.execute(select(func.count(), func.avg(extract("epoch", sr.resolved_at - sr.created_at) / 3600),
                                 func.avg(sr.rating),
                                 func.count().filter(sr.resolution_breached.is_(False)))
                          .where(sr.project_id == p.id, sr.resolved_at >= since)).one()
    n_resolved, avg_hours, csat, on_time = resolved
    units = db.execute(select(func.count(), func.count().filter(Unit.status.in_(OCCUPIED_STATUSES)))
                       .where(Unit.project_id == p.id)).one()
    coll = collections_summary(db, ctx, project_id=p.id, start=today - timedelta(days=30), end=today) \
        if ctx.can("view_collections", project_id=p.id) else None
    return {
        "project_id": p.id, "project_name": p.name, "units": units[0], "occupied_units": units[1],
        "open_requests": open_srs, "sla_breached_open": breached, "resolved_30d": n_resolved,
        "avg_resolution_hours": round(float(avg_hours), 1) if avg_hours is not None else None,
        "sla_compliance_pct": round(on_time / n_resolved * 100, 1) if n_resolved else None,
        "csat": round(float(csat), 2) if csat is not None else None,
        "open_work_orders": db.execute(select(func.count()).where(WorkOrder.project_id == p.id,
                                                                  WorkOrder.status.in_(WO_ACTIVE))).scalar_one(),
        "open_incidents": db.execute(select(func.count()).where(
            CommunityIncident.project_id == p.id,
            CommunityIncident.status.in_(("open", "acknowledged", "in_progress")))).scalar_one(),
        "amenity_bookings_30d": db.execute(select(func.count()).where(
            AmenityBooking.project_id == p.id, AmenityBooking.starts_at >= since,
            AmenityBooking.status.in_(("confirmed", "checked_in", "completed")))).scalar_one(),
        "service_orders_30d": db.execute(select(func.count()).where(
            ServiceOrder.project_id == p.id, ServiceOrder.scheduled_date >= since.date())).scalar_one(),
        "concierge_requests_30d": db.execute(select(func.count()).where(
            ConciergeRequest.project_id == p.id, ConciergeRequest.created_at >= since)).scalar_one(),
        "collections_30d": {k: coll[k] for k in ("billed", "collected", "collection_rate", "outstanding",
                                                 "overdue", "units_overdue")} if coll else None,
    }


def portfolio(db: Session, ctx: AccessContext, project_id: uuid.UUID | None = None) -> dict[str, Any]:
    projects = _projects(db, ctx, project_id)
    now = utcnow()
    since, today = now - timedelta(days=30), now.date()
    rows = [_project_kpis(db, ctx, p, since, today) for p in projects]
    ids = [p.id for p in projects if ctx.can("view_collections", project_id=p.id)]
    trend = []
    first = today.replace(day=1)
    for i in range(5, -1, -1):
        y, m = divmod(first.year * 12 + first.month - 1 - i, 12)
        start = date(y, m + 1, 1)
        end = (date(y + (m + 1) // 12, (m + 1) % 12 + 1, 1) - timedelta(days=1))
        billed = collected = Decimal("0")
        if ids:
            billed = db.execute(select(func.coalesce(func.sum(Invoice.total), 0)).where(
                Invoice.project_id.in_(ids), Invoice.issue_date.between(start, end),
                Invoice.status != "void")).scalar_one()
            collected = db.execute(select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.project_id.in_(ids), Payment.status == "succeeded", Payment.method != "opening_credit",
                func.date(Payment.paid_at).between(start, end))).scalar_one()
        trend.append({"month": start.strftime("%Y-%m"), "billed": money(billed), "collected": money(collected)})
    totals = {k: sum((r[k] or 0) for r in rows) for k in ("units", "occupied_units", "open_requests",
                                                          "sla_breached_open", "open_work_orders", "open_incidents")}
    return {"generated_at": now, "label": "calculated", "projects": rows, "totals": totals,
            "collections_trend": trend}


def operations(db: Session, ctx: AccessContext, project_id: uuid.UUID | None = None, days: int = 30
               ) -> dict[str, Any]:
    projects = _projects(db, ctx, project_id)
    ids = [p.id for p in projects]
    since = utcnow() - timedelta(days=days)
    sr = ServiceRequest
    by_status = dict(db.execute(select(sr.status, func.count()).where(sr.project_id.in_(ids), sr.created_at >= since)
                                .group_by(sr.status)).all())
    by_category = [{"category": n, "count": c} for n, c in db.execute(
        select(TicketCategory.name, func.count()).select_from(sr).join(TicketCategory, TicketCategory.id == sr.category_id)
        .where(sr.project_id.in_(ids), sr.created_at >= since).group_by(TicketCategory.name)
        .order_by(func.count().desc())).all()]
    daily = [{"date": d.isoformat(), "raised": c} for d, c in db.execute(
        select(func.date(sr.created_at), func.count()).where(sr.project_id.in_(ids), sr.created_at >= since)
        .group_by(func.date(sr.created_at)).order_by(func.date(sr.created_at))).all()]
    wo_status = dict(db.execute(select(WorkOrder.status, func.count()).where(
        WorkOrder.project_id.in_(ids), WorkOrder.created_at >= since).group_by(WorkOrder.status)).all())
    return {"label": "calculated", "days": days, "requests_by_status": by_status, "requests_by_category": by_category,
            "requests_per_day": daily, "work_orders_by_status": wo_status}
