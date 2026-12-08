"""Essential services: catalog, providers, slots, one-off orders, subscriptions, day sheet, delivery proof, billing.

Timing rules (all in the project's timezone):
* deliveries (`is_visit = False`): changes for day D close at the provider's `cutoff_time` on D-1, and also no later
  than `lead_time_hours` before the slot start (or midnight of D when there is no slot);
* home visits (`is_visit = True`): only the lead time applies, so same-day visits are possible.

Orders are billed when delivery is proven (OTP or photo), never at placement, so cancelled/failed orders are never
charged. Each order item is billed as its own line (`source_type="service_order_item"`) so it can be reversed alone.
"""

from __future__ import annotations

import uuid
from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, false, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Conflict, Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.security import constant_time_equals, random_numeric_code, sha256_hex
from app.core.utils import local_today, money, next_number, tax_of, tz, utcnow
from app.modules.billing import service as billing
from app.modules.billing.service import check_fee
from app.modules.essential_services.models import (
    DeliveryProof,
    ProviderProjectAssignment,
    ServiceCatalogItem,
    ServiceCategory,
    ServiceOrder,
    ServiceOrderItem,
    ServiceProvider,
    ServiceSlot,
    ServiceSubscription,
    SubscriptionPause,
)
from app.modules.essential_services.schemas import (
    AssignmentIn,
    CatalogItemIn,
    CatalogItemUpdate,
    ConfirmIn,
    OrderIn,
    OrderItemOut,
    OrderOut,
    OrderTransitionIn,
    PauseIn,
    ProofIn,
    ProviderIn,
    ProviderUpdate,
    SubscriptionIn,
    SubscriptionOut,
    SubscriptionUpdate,
)
from app.modules.notifications.service import notify
from app.modules.platform_core.models import Attachment, Project, StaffProfile, Unit
from app.modules.platform_core.recipients import unit_residents, users_with_permission
from app.modules.platform_core.service import project_settings, project_timezone

DEFAULT_CATEGORIES = [
    ("daily_essentials", "Daily essentials (milk, bread, newspaper)", "groceries"),
    ("groceries", "Groceries", "groceries"),
    ("laundry", "Laundry & ironing", "laundry"),
    ("home_cleaning", "Home cleaning", "cleaning"),
    ("car_wash", "Car wash", "car_wash"),
    ("pest_control", "Pest control", "pest_control"),
    ("other_services", "Other services", "other"),
]
MAX_DAYS_AHEAD = 30
MAX_OTP_FAILURES = 5
#: cancel reasons that generation may undo (the date became deliverable again)
REVIVABLE = ("paused", "vacation", "schedule_changed")
ACTIVE_ORDER_STATES = ("placed", "accepted", "out_for_delivery")


def _zone(db: Session, project_id: uuid.UUID):
    return tz(project_timezone(db, project_id))


def _unit(db: Session, unit_id: uuid.UUID) -> Unit:
    u = db.get(Unit, unit_id)
    if u is None:
        raise NotFound()
    return u


# ===================================================================================================== catalog


def ensure_categories(db: Session) -> None:
    existing = set(db.execute(select(ServiceCategory.code)).scalars())
    for code, name, kind in DEFAULT_CATEGORIES:
        if code not in existing:
            db.add(ServiceCategory(code=code, name=name, kind=kind))
    db.flush()


def category_by_code(db: Session, code: str) -> ServiceCategory:
    ensure_categories(db)
    c = db.execute(select(ServiceCategory).where(ServiceCategory.code == code)).scalar_one_or_none()
    if c is None:
        raise ValidationFailed(f"Unknown service category {code}")
    return c


def _provider_projects(db: Session, provider_id: uuid.UUID) -> set[uuid.UUID]:
    return set(db.execute(select(ProviderProjectAssignment.project_id).where(
        ProviderProjectAssignment.provider_id == provider_id, ProviderProjectAssignment.is_active.is_(True))).scalars())


def _require_provider_manager(db: Session, ctx: AccessContext, provider: ServiceProvider) -> None:
    """Providers are company-level master data; editing one needs `manage_service_catalog` on every project it
    serves (or anywhere, while it serves none)."""
    projects = _provider_projects(db, provider.id)
    if not projects:
        ctx.require_anywhere("manage_service_catalog")
        return
    for pid in projects:
        if not ctx.can("manage_service_catalog", project_id=pid):
            raise Forbidden("This provider also serves projects you do not manage")


def _templates_json(templates) -> dict[str, list[dict[str, str]]]:
    return {str(day): [{"start": t.start.strftime("%H:%M"), "end": t.end.strftime("%H:%M"), "capacity": t.capacity}
                       for t in slots] for day, slots in (templates or {}).items()}


def create_provider(db: Session, ctx: AccessContext, data: ProviderIn) -> ServiceProvider:
    ctx.require_anywhere("manage_service_catalog")
    p = ServiceProvider(name=data.name, vendor_id=data.vendor_id, phone=data.phone, cutoff_time=data.cutoff_time,
                        slot_templates=_templates_json(data.slot_templates), created_by=ctx.user_id)
    db.add(p)
    db.flush()
    audit(db, ctx, "service_provider.created", "service_provider", p.id, changes={"name": p.name})
    return p


def update_provider(db: Session, ctx: AccessContext, provider_id: uuid.UUID, data: ProviderUpdate) -> ServiceProvider:
    p = db.get(ServiceProvider, provider_id)
    if p is None:
        raise NotFound()
    _require_provider_manager(db, ctx, p)
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(p, k, _templates_json(data.slot_templates) if k == "slot_templates" else v)
    audit(db, ctx, "service_provider.updated", "service_provider", p.id, changes={k: str(v) for k, v in changes.items()})
    return p


def assign_provider(db: Session, ctx: AccessContext, provider_id: uuid.UUID, data: AssignmentIn
                    ) -> ProviderProjectAssignment:
    p = db.get(ServiceProvider, provider_id)
    if p is None:
        raise NotFound()
    ctx.require("manage_service_catalog", project_id=data.project_id, visible_perm="view_projects")
    cat = category_by_code(db, data.category_code)
    a = db.execute(select(ProviderProjectAssignment).where(
        ProviderProjectAssignment.provider_id == p.id, ProviderProjectAssignment.project_id == data.project_id,
        ProviderProjectAssignment.category_id == cat.id)).scalar_one_or_none()
    if a is None:
        a = ProviderProjectAssignment(provider_id=p.id, project_id=data.project_id, category_id=cat.id)
        db.add(a)
    a.is_active = data.is_active
    db.flush()
    audit(db, ctx, "service_provider.assigned", "service_provider", p.id, project_id=data.project_id,
          changes={"category": cat.code, "active": data.is_active})
    return a


def list_providers(db: Session, ctx: AccessContext, project_id: uuid.UUID | None) -> list[ServiceProvider]:
    if not (ctx.has_permission_anywhere("manage_service_catalog") or ctx.has_permission_anywhere(
            "fulfil_service_order")):
        raise Forbidden()
    stmt = select(ServiceProvider)
    if project_id:
        stmt = stmt.where(ServiceProvider.id.in_(select(ProviderProjectAssignment.provider_id).where(
            ProviderProjectAssignment.project_id == project_id, ProviderProjectAssignment.is_active.is_(True))))
    return list(db.execute(stmt.order_by(ServiceProvider.name)).scalars())


def create_catalog_item(db: Session, ctx: AccessContext, data: CatalogItemIn) -> ServiceCatalogItem:
    p = db.get(ServiceProvider, data.provider_id)
    if p is None:
        raise NotFound()
    _require_provider_manager(db, ctx, p)
    cat = category_by_code(db, data.category_code)
    item = ServiceCatalogItem(category_id=cat.id, **data.model_dump(exclude={"category_code"}), created_by=ctx.user_id)
    db.add(item)
    db.flush()
    db.refresh(item)
    audit(db, ctx, "service_catalog.created", "service_catalog_item", item.id,
          changes={"name": item.name, "price": item.price})
    return item


def update_catalog_item(db: Session, ctx: AccessContext, item_id: uuid.UUID, data: CatalogItemUpdate
                        ) -> ServiceCatalogItem:
    item = db.get(ServiceCatalogItem, item_id)
    if item is None:
        raise NotFound()
    _require_provider_manager(db, ctx, item.provider)
    changes = data.model_dump(exclude_unset=True)
    if "available_days" in changes and (not changes["available_days"] or any(
            d not in range(7) for d in changes["available_days"])):
        raise ValidationFailed("available_days must be weekdays 0-6")
    for k, v in changes.items():
        setattr(item, k, v)
    # Price changes apply to new orders/subscriptions only; subscriptions keep the price they were confirmed at.
    audit(db, ctx, "service_catalog.updated", "service_catalog_item", item.id,
          changes={k: str(v) for k, v in changes.items()})
    return item


def _can_browse(ctx: AccessContext, project_id: uuid.UUID) -> bool:
    return any(ctx.can(p, project_id=project_id) for p in ("order_service", "manage_service_catalog",
                                                         "fulfil_service_order"))


def catalog(db: Session, ctx: AccessContext, project_id: uuid.UUID | None, category_code: str | None = None,
            q: str | None = None) -> list[ServiceCatalogItem]:
    stmt = select(ServiceCatalogItem).where(ServiceCatalogItem.is_active.is_(True))
    if project_id:
        if not _can_browse(ctx, project_id):
            raise NotFound()
        stmt = stmt.join(ProviderProjectAssignment, and_(
            ProviderProjectAssignment.provider_id == ServiceCatalogItem.provider_id,
            ProviderProjectAssignment.category_id == ServiceCatalogItem.category_id,
            ProviderProjectAssignment.project_id == project_id, ProviderProjectAssignment.is_active.is_(True)))
    elif not ctx.has_permission_anywhere("manage_service_catalog"):
        raise ValidationFailed("project_id is required")
    if category_code:
        stmt = stmt.where(ServiceCatalogItem.category_id == category_by_code(db, category_code).id)
    if q:
        stmt = stmt.where(ServiceCatalogItem.name.ilike(f"%{q.strip()[:50]}%"))
    rows = db.execute(stmt.order_by(ServiceCatalogItem.name)).scalars().all()
    return [r for r in rows if r.provider.is_active]


def catalog_item_out(item: ServiceCatalogItem) -> dict[str, Any]:
    from app.modules.essential_services.schemas import CatalogItemOut

    o = CatalogItemOut.model_validate(item)
    o.category_code = item.category.code
    o.provider_name = item.provider.name
    return o.model_dump(mode="json")


def _assigned(db: Session, provider_id: uuid.UUID, category_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    return db.execute(select(ProviderProjectAssignment.id).where(
        ProviderProjectAssignment.provider_id == provider_id, ProviderProjectAssignment.category_id == category_id,
        ProviderProjectAssignment.project_id == project_id, ProviderProjectAssignment.is_active.is_(True))
    ).first() is not None


# ===================================================================================================== timing & slots


def change_deadline(db: Session, provider: ServiceProvider, project_id: uuid.UUID, day: date,
                    slot_start: time | None, lead_hours: int, is_visit: bool) -> datetime:
    zone = _zone(db, project_id)
    start = datetime.combine(day, slot_start or time(0, 0), tzinfo=zone)
    deadline = start - timedelta(hours=lead_hours)
    if not is_visit:
        deadline = min(deadline, datetime.combine(day - timedelta(days=1), provider.cutoff_time, tzinfo=zone))
    return deadline


def earliest_changeable_date(db: Session, provider: ServiceProvider, project_id: uuid.UUID) -> date:
    """First delivery date whose cut-off has not passed."""
    zone = _zone(db, project_id)
    now_local = utcnow().astimezone(zone)
    today = now_local.date()
    return today + timedelta(days=1 if now_local.time() < provider.cutoff_time else 2)


def ensure_slots(db: Session, provider: ServiceProvider, project_id: uuid.UUID, day: date) -> list[ServiceSlot]:
    for t in (provider.slot_templates or {}).get(str(day.weekday()), []):
        db.execute(pg_insert(ServiceSlot).values(
            id=uuid.uuid4(), project_id=project_id, provider_id=provider.id, slot_date=day,
            start_time=time.fromisoformat(t["start"]), end_time=time.fromisoformat(t["end"]), capacity=t["capacity"],
            booked=0).on_conflict_do_nothing(index_elements=["provider_id", "project_id", "slot_date", "start_time"]))
    return list(db.execute(select(ServiceSlot).where(
        ServiceSlot.provider_id == provider.id, ServiceSlot.project_id == project_id, ServiceSlot.slot_date == day)
        .order_by(ServiceSlot.start_time).execution_options(populate_existing=True)).scalars())


def available_slots(db: Session, ctx: AccessContext, project_id: uuid.UUID, provider_id: uuid.UUID, day: date,
                    catalog_item_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    if not _can_browse(ctx, project_id):
        raise NotFound()
    provider = db.get(ServiceProvider, provider_id)
    if provider is None or project_id not in _provider_projects(db, provider_id):
        raise NotFound()
    item = db.get(ServiceCatalogItem, catalog_item_id) if catalog_item_id else None
    now = utcnow()
    out = []
    for s in ensure_slots(db, provider, project_id, day):
        open_ = True
        if item is not None:
            open_ = now < change_deadline(db, provider, project_id, day, s.start_time, item.lead_time_hours,
                                          item.is_visit)
        remaining = max(0, s.capacity - s.booked)
        out.append({"id": s.id, "provider_id": s.provider_id, "slot_date": s.slot_date, "start_time": s.start_time,
                    "end_time": s.end_time, "capacity": s.capacity, "booked": s.booked, "remaining": remaining,
                    "available": remaining > 0 and open_})
    return out


def _book_slot(db: Session, slot_id: uuid.UUID) -> None:
    row = db.execute(update(ServiceSlot).where(ServiceSlot.id == slot_id, ServiceSlot.booked < ServiceSlot.capacity)
                     .values(booked=ServiceSlot.booked + 1).returning(ServiceSlot.id)
                     .execution_options(synchronize_session=False)).first()
    if row is None:
        raise Conflict("That slot is full; pick another slot")


def _release_slot(db: Session, slot_id: uuid.UUID | None) -> None:
    if slot_id:
        db.execute(update(ServiceSlot).where(ServiceSlot.id == slot_id, ServiceSlot.booked > 0)
                   .values(booked=ServiceSlot.booked - 1).execution_options(synchronize_session=False))


# ===================================================================================================== orders


def _price_lines(items: list[tuple[ServiceCatalogItem, Decimal, Decimal, Decimal]]):
    """items: (catalog item, quantity, unit price, tax rate) -> (lines, subtotal, tax, total)."""
    lines = []
    subtotal = tax = Decimal("0")
    for item, qty, price, rate in items:
        line_total = money(qty * price)
        lines.append((item, qty, price, rate, line_total))
        subtotal += line_total
        tax += tax_of(line_total, rate)
    return lines, money(subtotal), money(tax), money(subtotal + tax)


def _order_number(db: Session, project_id: uuid.UUID) -> str:
    code = db.execute(select(Project.code).where(Project.id == project_id)).scalar_one()
    return next_number(db, f"so:{code}", f"SO-{code}")


def create_order(db: Session, ctx: AccessContext, data: OrderIn) -> ServiceOrder:
    unit = _unit(db, data.unit_id)
    ctx.require("order_service", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_units")
    ids = list(dict.fromkeys(i.catalog_item_id for i in data.items))
    if len(ids) != len(data.items):
        raise ValidationFailed("List each item once")
    items = {i.id: i for i in db.execute(select(ServiceCatalogItem).where(ServiceCatalogItem.id.in_(ids))).scalars()}
    if len(items) != len(ids) or any(not i.is_active for i in items.values()):
        raise ValidationFailed("One or more items are not available")
    first = next(iter(items.values()))
    if any(i.provider_id != first.provider_id or i.category_id != first.category_id for i in items.values()):
        raise ValidationFailed("All items in an order must come from the same provider and category")
    provider = first.provider
    if not provider.is_active or not _assigned(db, provider.id, first.category_id, unit.project_id):
        raise ValidationFailed("This service is not offered in your project")
    today = local_today(project_timezone(db, unit.project_id))
    if not (today <= data.scheduled_date <= today + timedelta(days=MAX_DAYS_AHEAD)):
        raise ValidationFailed(f"Orders can be scheduled up to {MAX_DAYS_AHEAD} days ahead")
    if any(data.scheduled_date.weekday() not in i.available_days for i in items.values()):
        raise ValidationFailed("Not available on that day of the week")
    slot = None
    needs_slot = any(i.is_visit for i in items.values()) and bool(
        (provider.slot_templates or {}).get(str(data.scheduled_date.weekday())))
    if data.slot_id:
        ensure_slots(db, provider, unit.project_id, data.scheduled_date)
        slot = db.get(ServiceSlot, data.slot_id)
        if slot is None or slot.provider_id != provider.id or slot.project_id != unit.project_id \
                or slot.slot_date != data.scheduled_date:
            raise ValidationFailed("That slot does not belong to this provider and date")
    elif needs_slot:
        raise ValidationFailed("Choose a time slot")
    now = utcnow()
    for i in items.values():
        deadline = change_deadline(db, provider, unit.project_id, data.scheduled_date,
                                   slot.start_time if slot else None, i.lead_time_hours, i.is_visit)
        if now >= deadline:
            raise ValidationFailed(f"Too late to order {i.name} for that date/slot (closed at "
                                   f"{deadline.strftime('%Y-%m-%d %H:%M')})", details={"deadline": deadline})
    qty = {i.catalog_item_id: i.quantity for i in data.items}
    lines, subtotal, tax, total = _price_lines([(items[i], qty[i], items[i].price, items[i].tax_rate) for i in ids])
    check_fee(data.expected_total, total, "This order")
    if slot:
        _book_slot(db, slot.id)
    o = ServiceOrder(number=_order_number(db, unit.project_id), project_id=unit.project_id, unit_id=unit.id,
                     tower_id=unit.tower_id, placed_by=ctx.user_id, provider_id=provider.id,
                     category_id=first.category_id, slot_id=slot.id if slot else None,
                     scheduled_date=data.scheduled_date,
                     slot_label=f"{slot.start_time.strftime('%H:%M')}-{slot.end_time.strftime('%H:%M')}" if slot
                     else None, status="placed", instructions=data.instructions, subtotal=subtotal, tax_amount=tax,
                     total=total, created_by=ctx.user_id)
    db.add(o)
    db.flush()
    for item, q, price, rate, line_total in lines:
        db.add(ServiceOrderItem(order_id=o.id, catalog_item_id=item.id, name=item.name,
                                unit_of_measure=item.unit_of_measure, quantity=q, unit_price=price, tax_rate=rate,
                                line_total=line_total))
    db.flush()
    db.refresh(o)
    audit(db, ctx, "service_order.placed", "service_order", o.id, project_id=o.project_id,
          changes={"number": o.number, "total": total, "date": o.scheduled_date})
    return o


def _provider_restriction(db: Session, ctx: AccessContext) -> list[uuid.UUID] | None:
    """Vendor / provider staff fulfil only their own provider's orders; in-house desk staff fulfil all."""
    if ctx.has_permission_anywhere("manage_service_catalog"):
        return None
    profiles = db.execute(select(StaffProfile.vendor_id, StaffProfile.service_provider_id).where(
        StaffProfile.user_id == ctx.user_id, StaffProfile.is_active.is_(True))).all()
    vendor_ids = [v for v, _ in profiles if v]
    provider_ids = [p for _, p in profiles if p]
    if not vendor_ids and not provider_ids:
        return None
    if vendor_ids:
        provider_ids += list(db.execute(select(ServiceProvider.id).where(
            ServiceProvider.vendor_id.in_(vendor_ids))).scalars())
    return provider_ids


def orders_stmt(db: Session, ctx: AccessContext):
    restriction = _provider_restriction(db, ctx)
    fulfil = ctx.clause(ServiceOrder, "fulfil_service_order")
    if restriction is not None:
        fulfil = and_(fulfil, ServiceOrder.provider_id.in_(restriction) if restriction else false())
    return select(ServiceOrder).where(or_(fulfil, ctx.clause(ServiceOrder, "manage_service_catalog"),
                                          ServiceOrder.unit_id.in_(list(ctx.unit_ids_for("order_service")))))


def _get_order(db: Session, ctx: AccessContext, order_id: uuid.UUID, lock: bool = True) -> ServiceOrder:
    stmt = orders_stmt(db, ctx).where(ServiceOrder.id == order_id)
    if lock:
        stmt = stmt.with_for_update(of=ServiceOrder)
    o = db.execute(stmt).scalar_one_or_none()
    if o is None:
        raise NotFound()
    return o


def _is_staff(ctx: AccessContext, o: ServiceOrder) -> bool:
    return ctx.can_on("fulfil_service_order", o) or ctx.can_on("manage_service_catalog", o)


def _is_resident(ctx: AccessContext, o: ServiceOrder) -> bool:
    return o.unit_id in ctx.unit_ids_for("order_service")


def _order_deadline(db: Session, o: ServiceOrder) -> datetime:
    provider = db.get(ServiceProvider, o.provider_id)
    items = [db.get(ServiceCatalogItem, i.catalog_item_id) for i in o.items]
    slot_start = db.get(ServiceSlot, o.slot_id).start_time if o.slot_id else None
    return min(change_deadline(db, provider, o.project_id, o.scheduled_date, slot_start, i.lead_time_hours,
                               i.is_visit) for i in items) if items else utcnow()


def order_out(db: Session, o: ServiceOrder) -> dict[str, Any]:
    out = OrderOut.model_validate(o)
    out.items = [OrderItemOut.model_validate(i) for i in o.items]
    out.unit_number = db.execute(select(Unit.unit_number).where(Unit.id == o.unit_id)).scalar_one_or_none()
    out.provider_name = db.execute(select(ServiceProvider.name).where(ServiceProvider.id == o.provider_id)
                                   ).scalar_one_or_none()
    if o.status in ("placed", "accepted"):
        out.change_deadline = _order_deadline(db, o)
    return out.model_dump(mode="json")


def transition_order(db: Session, ctx: AccessContext, order_id: uuid.UUID, data: OrderTransitionIn) -> ServiceOrder:
    o = _get_order(db, ctx, order_id)
    staff = _is_staff(ctx, o)
    a = data.action
    if a in ("accept", "dispatch", "fail") and not staff:
        raise Forbidden()
    residents = unit_residents(db, o.unit_id, "order_service")
    if a == "accept":
        if o.status != "placed":
            raise InvalidTransition(f"Order is {o.status}")
        o.status = "accepted"
    elif a == "dispatch":
        if o.status not in ("placed", "accepted"):
            raise InvalidTransition(f"Order is {o.status}")
        if o.scheduled_date > local_today(project_timezone(db, o.project_id)):
            raise InvalidTransition("The order is scheduled for a later date")
        otp = random_numeric_code(4)
        o.delivery_otp_hash = sha256_hex(f"{o.id}:{otp}")
        o.status = "out_for_delivery"
        notify(db, residents, title=f"Order {o.number} is on its way",
               body=f"Share code {otp} with the delivery person to confirm receipt.", category="service",
               project_id=o.project_id, link=f"/services/orders/{o.id}", priority="high",
               entity_type="service_order", entity_id=o.id)
    elif a == "fail":
        if o.status not in ACTIVE_ORDER_STATES:
            raise InvalidTransition(f"Order is {o.status}")
        if not data.reason:
            raise ValidationFailed("A reason is required")
        o.status, o.failure_reason = "failed", data.reason
        _release_slot(db, o.slot_id)
        notify(db, residents, title=f"Order {o.number} could not be completed", body=data.reason, category="service",
               project_id=o.project_id, priority="high", entity_type="service_order", entity_id=o.id)
    elif a == "cancel":
        if o.status not in ("placed", "accepted") and not (staff and o.status == "out_for_delivery"):
            raise InvalidTransition(f"Order is {o.status}")
        if not staff:
            if not _is_resident(ctx, o):
                raise Forbidden()
            if utcnow() >= _order_deadline(db, o):
                raise InvalidTransition("The change cut-off for this order has passed")
        o.status = "cancelled"
        o.cancel_reason = data.reason or ("Cancelled by staff" if staff and not _is_resident(ctx, o)
                                          else "Cancelled by resident")
        _release_slot(db, o.slot_id)
        if staff and not _is_resident(ctx, o):
            notify(db, residents, title=f"Order {o.number} cancelled", body=o.cancel_reason, category="service",
                   project_id=o.project_id, priority="high", entity_type="service_order", entity_id=o.id)
    audit(db, ctx, f"service_order.{a}", "service_order", o.id, project_id=o.project_id,
          changes={"status": o.status, "reason": data.reason})
    return o


def record_proof(db: Session, ctx: AccessContext, order_id: uuid.UUID, data: ProofIn) -> ServiceOrder | None:
    """Mark delivered with proof. Returns None for a wrong OTP: the failed attempt must be committed (it counts
    towards MAX_OTP_FAILURES), so the caller reports the error without rolling back."""
    o = _get_order(db, ctx, order_id)
    if not ctx.can_on("fulfil_service_order", o):
        raise Forbidden()
    if o.status not in ("accepted", "out_for_delivery"):
        raise InvalidTransition(f"Order is {o.status}")
    if data.otp:
        failures = db.execute(select(func.count()).select_from(DeliveryProof).where(
            DeliveryProof.order_id == o.id, DeliveryProof.proof_type == "otp",
            DeliveryProof.otp_verified.is_(False))).scalar_one()
        if failures >= MAX_OTP_FAILURES:
            raise InvalidTransition("Too many wrong codes; record a photo proof instead")
        ok = bool(o.delivery_otp_hash) and constant_time_equals(sha256_hex(f"{o.id}:{data.otp}"), o.delivery_otp_hash)
        db.add(DeliveryProof(order_id=o.id, project_id=o.project_id, proof_type="otp", otp_verified=ok,
                             recorded_by=ctx.user_id))
        if not ok:
            db.flush()
            audit(db, ctx, "service_order.otp_failed", "service_order", o.id, project_id=o.project_id)
            return None
    else:
        att = db.get(Attachment, data.attachment_id)
        if att is None or att.project_id != o.project_id or att.uploaded_by != ctx.user_id \
                or att.purpose != "delivery_proof":
            raise ValidationFailed("Upload the photo as a delivery_proof attachment for this project first")
        db.add(DeliveryProof(order_id=o.id, project_id=o.project_id, proof_type="photo", attachment_id=att.id,
                             recorded_by=ctx.user_id))
    o.status = "delivered"
    o.delivered_at = utcnow()
    _charge_order(db, o, ctx.user_id)
    notify(db, unit_residents(db, o.unit_id, "order_service"), title=f"Order {o.number} delivered",
           body=f"Amount {o.total}. Rate the service in the app.", category="service", project_id=o.project_id,
           link=f"/services/orders/{o.id}", entity_type="service_order", entity_id=o.id)
    audit(db, ctx, "service_order.delivered", "service_order", o.id, project_id=o.project_id,
          changes={"proof": "otp" if data.otp else "photo", "total": o.total})
    return o


def _charge_order(db: Session, o: ServiceOrder, actor: uuid.UUID | None) -> None:
    if o.charged_at is not None or o.total <= 0:
        return
    cat = db.get(ServiceCategory, o.category_id)
    billing.post_charges(db, unit_id=o.unit_id, charge_code="service_order", actor_id=actor, lines=[
        {"description": f"{cat.name}: {i.name} x {i.quantity.normalize()} ({o.number}, {o.scheduled_date})",
         "amount": i.line_total, "tax_rate": i.tax_rate, "source_type": "service_order_item", "source_id": i.id}
        for i in o.items])
    o.charged_at = utcnow()


def refund_order(db: Session, ctx: AccessContext, o: ServiceOrder, reason: str) -> None:
    for i in o.items:
        billing.reverse_charge(db, source_type="service_order_item", source_id=i.id, reason=reason,
                               actor_id=ctx.user_id)


def confirm_order(db: Session, ctx: AccessContext, order_id: uuid.UUID, data: ConfirmIn) -> ServiceOrder:
    o = _get_order(db, ctx, order_id)
    if not _is_resident(ctx, o):
        raise Forbidden()
    if o.status != "delivered" or o.confirmed_at:
        raise InvalidTransition("Only delivered orders can be rated, once")
    o.confirmed_at = utcnow()
    o.rating = data.rating
    avg = db.execute(select(func.avg(ServiceOrder.rating)).where(ServiceOrder.provider_id == o.provider_id,
                                                                  ServiceOrder.rating.is_not(None))).scalar_one()
    db.get(ServiceProvider, o.provider_id).rating = money(avg) if avg is not None else None
    if data.rating <= 2:
        notify(db, users_with_permission(db, "manage_service_catalog", project_id=o.project_id, include_company=False),
               title=f"Low rating ({data.rating}/5) for {o.number}", body=data.comment or "", category="service",
               project_id=o.project_id, priority="high", entity_type="service_order", entity_id=o.id)
    audit(db, ctx, "service_order.rated", "service_order", o.id, project_id=o.project_id,
          changes={"rating": data.rating, "comment": data.comment})
    return o


def day_sheet(db: Session, ctx: AccessContext, project_id: uuid.UUID, day: date,
              provider_id: uuid.UUID | None = None) -> dict[str, Any]:
    if not (ctx.can("fulfil_service_order", project_id=project_id)
            or ctx.can("manage_service_catalog", project_id=project_id)):
        ctx.require("fulfil_service_order", project_id=project_id, visible_perm="view_projects")
    stmt = orders_stmt(db, ctx).where(ServiceOrder.project_id == project_id, ServiceOrder.scheduled_date == day,
                                      ServiceOrder.status.in_(ACTIVE_ORDER_STATES + ("delivered", "failed")))
    if provider_id:
        stmt = stmt.where(ServiceOrder.provider_id == provider_id)
    rows = db.execute(stmt.join(Unit, Unit.id == ServiceOrder.unit_id)
                      .order_by(ServiceOrder.slot_label.nulls_first(), Unit.unit_number)).scalars().all()
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for o in rows:
        if o.status != "failed":
            for i in o.items:
                totals[f"{i.name} ({i.unit_of_measure})"] += i.quantity
    by_status: dict[str, int] = defaultdict(int)
    for o in rows:
        by_status[o.status] += 1
    return {"project_id": project_id, "date": day, "orders": [order_out(db, o) for o in rows],
            "item_totals": {k: str(v.normalize()) for k, v in sorted(totals.items())}, "by_status": dict(by_status)}


# ===================================================================================================== subscriptions


def occurs_on(sub: ServiceSubscription, d: date, available_days: list[int]) -> bool:
    if d < sub.start_date or (sub.end_date and d > sub.end_date) or d.weekday() not in available_days:
        return False
    delta = (d - sub.start_date).days
    days = sub.days_of_week or []
    f = sub.frequency
    if f == "daily":
        return not days or d.weekday() in days
    if f == "alternate_days":
        return delta % 2 == 0
    if f == "weekly":
        return d.weekday() in (days or [sub.start_date.weekday()])
    if f == "fortnightly":
        week0 = sub.start_date - timedelta(days=sub.start_date.weekday())
        return ((d - week0).days // 7) % 2 == 0 and d.weekday() in (days or [sub.start_date.weekday()])
    if f == "monthly":
        last = monthrange(d.year, d.month)[1]
        return d.day == min(sub.start_date.day, last)
    if f == "custom":
        return delta % (sub.interval_days or 1) == 0
    return False


def _pauses(db: Session, sub_id: uuid.UUID) -> list[SubscriptionPause]:
    return list(db.execute(select(SubscriptionPause).where(SubscriptionPause.subscription_id == sub_id,
                                                           SubscriptionPause.is_cancelled.is_(False))
                           .order_by(SubscriptionPause.start_date)).scalars())


def _paused(pauses: list[SubscriptionPause], d: date) -> SubscriptionPause | None:
    for p in pauses:
        if p.start_date <= d and (p.end_date is None or d <= p.end_date):
            return p
    return None


def per_delivery_total(sub: ServiceSubscription) -> Decimal:
    line = money(sub.quantity * sub.unit_price)
    return money(line + tax_of(line, sub.tax_rate))


def _fill_order_from_sub(o: ServiceOrder, sub: ServiceSubscription, item: ServiceCatalogItem) -> None:
    line = money(sub.quantity * sub.unit_price)
    tax = tax_of(line, sub.tax_rate)
    o.subtotal, o.tax_amount, o.total = line, money(tax), money(line + tax)
    o.instructions = sub.instructions
    o.slot_label = sub.preferred_slot_start.strftime("%H:%M") if sub.preferred_slot_start else None


def generate_for_subscription(db: Session, sub: ServiceSubscription, through: date) -> int:
    """Create (or revive) orders for occurrences up to `through`. Idempotent: (subscription_id, occurrence_date) is
    unique, and dates already generated are skipped."""
    if sub.status not in ("active", "paused"):
        return 0
    item = db.get(ServiceCatalogItem, sub.catalog_item_id)
    today = local_today(project_timezone(db, sub.project_id))
    start = max(sub.start_date, today, (sub.generated_through + timedelta(days=1)) if sub.generated_through
                else sub.start_date)
    if sub.end_date:
        through = min(through, sub.end_date)
    if start > through:
        return 0
    pauses = _pauses(db, sub.id)
    existing = {o.occurrence_date: o for o in db.execute(select(ServiceOrder).where(
        ServiceOrder.subscription_id == sub.id, ServiceOrder.occurrence_date >= start,
        ServiceOrder.occurrence_date <= through)).scalars()}
    unit = db.get(Unit, sub.unit_id)
    created = 0
    d = start
    while d <= through:
        if occurs_on(sub, d, item.available_days) and not _paused(pauses, d):
            o = existing.get(d)
            if o is None:
                o = ServiceOrder(number=_order_number(db, sub.project_id), project_id=sub.project_id,
                                 unit_id=sub.unit_id, tower_id=unit.tower_id, placed_by=sub.created_by,
                                 provider_id=sub.provider_id, category_id=item.category_id, scheduled_date=d,
                                 occurrence_date=d, subscription_id=sub.id, status="placed", created_by=sub.created_by)
                _fill_order_from_sub(o, sub, item)
                db.add(o)
                db.flush()
                db.add(ServiceOrderItem(order_id=o.id, catalog_item_id=item.id, name=item.name,
                                        unit_of_measure=item.unit_of_measure, quantity=sub.quantity,
                                        unit_price=sub.unit_price, tax_rate=sub.tax_rate,
                                        line_total=money(sub.quantity * sub.unit_price)))
                created += 1
            elif o.status == "cancelled" and o.cancel_reason in REVIVABLE:
                o.status, o.cancel_reason = "placed", None
                _sync_order_quantity(db, o, sub, item)
                created += 1
        d += timedelta(days=1)
    sub.generated_through = through
    db.flush()
    return created


def _sync_order_quantity(db: Session, o: ServiceOrder, sub: ServiceSubscription, item: ServiceCatalogItem) -> None:
    for i in o.items:
        i.quantity, i.line_total = sub.quantity, money(sub.quantity * i.unit_price)
    _fill_order_from_sub(o, sub, item)


def generate_all(db: Session, project_id: uuid.UUID | None = None) -> dict[str, int]:
    stmt = select(ServiceSubscription).where(ServiceSubscription.status.in_(("active", "paused")))
    if project_id:
        stmt = stmt.where(ServiceSubscription.project_id == project_id)
    created = ended = 0
    horizons: dict[uuid.UUID, date] = {}
    for sub in db.execute(stmt.with_for_update(skip_locked=True)).scalars().all():
        if sub.project_id not in horizons:
            today = local_today(project_timezone(db, sub.project_id))
            horizons[sub.project_id] = today + timedelta(
                days=project_settings(db, sub.project_id).services.subscription_horizon_days)
        if sub.end_date and sub.end_date < local_today(project_timezone(db, sub.project_id)):
            sub.status = "ended"
            ended += 1
            continue
        created += generate_for_subscription(db, sub, horizons[sub.project_id])
    return {"orders_created": created, "subscriptions_ended": ended}


def create_subscription(db: Session, ctx: AccessContext, data: SubscriptionIn) -> ServiceSubscription:
    unit = _unit(db, data.unit_id)
    ctx.require("order_service", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_units")
    item = db.get(ServiceCatalogItem, data.catalog_item_id)
    if item is None or not item.is_active or not item.provider.is_active or not _assigned(
            db, item.provider_id, item.category_id, unit.project_id):
        raise ValidationFailed("This item is not available in your project")
    if not item.subscribable:
        raise ValidationFailed("This item cannot be subscribed to")
    earliest = earliest_changeable_date(db, item.provider, unit.project_id)
    if data.start_date < earliest:
        raise ValidationFailed(f"The earliest start date is {earliest.isoformat()}", details={"earliest": earliest})
    sub = ServiceSubscription(project_id=unit.project_id, unit_id=unit.id, provider_id=item.provider_id,
                              catalog_item_id=item.id, quantity=data.quantity, frequency=data.frequency,
                              days_of_week=sorted(set(data.days_of_week)),
                              interval_days=data.interval_days if data.frequency == "custom" else None,
                              start_date=data.start_date, end_date=data.end_date, unit_price=item.price,
                              tax_rate=item.tax_rate, preferred_slot_start=data.preferred_slot_start,
                              instructions=data.instructions, status="active", created_by=ctx.user_id)
    check_fee(data.expected_unit_total, per_delivery_total(sub), "Each delivery")
    if not any(occurs_on(sub, sub.start_date + timedelta(days=k), item.available_days) for k in range(62)):
        raise ValidationFailed("This schedule has no delivery days for this item")
    db.add(sub)
    db.flush()
    horizon = local_today(project_timezone(db, unit.project_id)) + timedelta(
        days=project_settings(db, unit.project_id).services.subscription_horizon_days)
    generate_for_subscription(db, sub, horizon)
    audit(db, ctx, "subscription.created", "service_subscription", sub.id, project_id=sub.project_id,
          changes={"item": item.name, "quantity": sub.quantity, "frequency": sub.frequency,
                   "unit_price": sub.unit_price})
    return sub


def subscriptions_stmt(db: Session, ctx: AccessContext):
    return select(ServiceSubscription).where(or_(
        ServiceSubscription.unit_id.in_(list(ctx.unit_ids_for("order_service"))),
        ctx.clause(ServiceSubscription, "manage_service_catalog"),
        ctx.clause(ServiceSubscription, "fulfil_service_order")))


def _resident_sub(db: Session, ctx: AccessContext, sub_id: uuid.UUID) -> ServiceSubscription:
    sub = db.execute(select(ServiceSubscription).where(ServiceSubscription.id == sub_id)
                     .with_for_update(of=ServiceSubscription)).scalar_one_or_none()
    if sub is None:
        raise NotFound()
    if sub.unit_id not in ctx.unit_ids_for("order_service"):
        if db.execute(subscriptions_stmt(db, ctx).where(ServiceSubscription.id == sub_id)).first():
            raise Forbidden("Only the unit's residents can change a subscription")
        raise NotFound()
    if sub.status not in ("active", "paused"):
        raise InvalidTransition(f"Subscription is {sub.status}")
    return sub


def _cancel_future_orders(db: Session, sub: ServiceSubscription, start: date, end: date | None, reason: str) -> int:
    stmt = select(ServiceOrder).where(ServiceOrder.subscription_id == sub.id, ServiceOrder.status == "placed",
                                      ServiceOrder.occurrence_date >= start)
    if end:
        stmt = stmt.where(ServiceOrder.occurrence_date <= end)
    rows = db.execute(stmt.with_for_update()).scalars().all()
    for o in rows:
        o.status, o.cancel_reason = "cancelled", reason
    return len(rows)


def pause_subscription(db: Session, ctx: AccessContext, sub_id: uuid.UUID, kind: str, data: PauseIn
                       ) -> ServiceSubscription:
    """kind: skip (one date) | vacation (date range) | pause (open-ended until resumed)."""
    sub = _resident_sub(db, ctx, sub_id)
    item = db.get(ServiceCatalogItem, sub.catalog_item_id)
    earliest = earliest_changeable_date(db, item.provider, sub.project_id)
    if data.start_date < earliest:
        raise ValidationFailed(f"Changes are possible from {earliest.isoformat()} (the provider's cut-off has passed "
                               f"for earlier dates)", details={"earliest": earliest})
    end = data.start_date if kind == "skip" else data.end_date
    if kind == "skip" and not occurs_on(sub, data.start_date, item.available_days):
        raise ValidationFailed("There is no delivery on that date")
    if kind == "vacation" and end is None:
        raise ValidationFailed("A vacation needs an end date")
    if kind == "pause":
        end = None
        sub.status = "paused"
    if _paused(_pauses(db, sub.id), data.start_date) and kind == "skip":
        raise Conflict("That date is already paused")
    db.add(SubscriptionPause(subscription_id=sub.id, project_id=sub.project_id, pause_type=kind,
                             start_date=data.start_date, end_date=end, created_by=ctx.user_id))
    cancelled = _cancel_future_orders(db, sub, data.start_date, end,
                                      {"skip": "skipped", "vacation": "vacation", "pause": "paused"}[kind])
    db.flush()
    audit(db, ctx, f"subscription.{kind}", "service_subscription", sub.id, project_id=sub.project_id,
          changes={"from": data.start_date, "to": end, "orders_cancelled": cancelled})
    return sub


def resume_subscription(db: Session, ctx: AccessContext, sub_id: uuid.UUID) -> ServiceSubscription:
    sub = _resident_sub(db, ctx, sub_id)
    item = db.get(ServiceCatalogItem, sub.catalog_item_id)
    earliest = earliest_changeable_date(db, item.provider, sub.project_id)
    changed = False
    for p in _pauses(db, sub.id):
        # resume ends open-ended pauses only; planned skips and vacations stay in force
        if p.pause_type != "pause" or (p.end_date is not None and p.end_date < earliest):
            continue
        if p.start_date >= earliest:
            p.is_cancelled = True
        else:
            p.end_date = earliest - timedelta(days=1)
        changed = True
    if not changed and sub.status != "paused":
        raise InvalidTransition("Nothing to resume")
    sub.status = "active"
    if sub.generated_through and sub.generated_through >= earliest:
        sub.generated_through = earliest - timedelta(days=1)
    db.flush()
    horizon = local_today(project_timezone(db, sub.project_id)) + timedelta(
        days=project_settings(db, sub.project_id).services.subscription_horizon_days)
    generate_for_subscription(db, sub, horizon)
    audit(db, ctx, "subscription.resumed", "service_subscription", sub.id, project_id=sub.project_id,
          changes={"from": earliest})
    return sub


def cancel_subscription(db: Session, ctx: AccessContext, sub_id: uuid.UUID) -> ServiceSubscription:
    sub = _resident_sub(db, ctx, sub_id)
    item = db.get(ServiceCatalogItem, sub.catalog_item_id)
    earliest = earliest_changeable_date(db, item.provider, sub.project_id)
    sub.status = "cancelled"
    sub.end_date = earliest - timedelta(days=1)
    cancelled = _cancel_future_orders(db, sub, earliest, None, "subscription cancelled")
    audit(db, ctx, "subscription.cancelled", "service_subscription", sub.id, project_id=sub.project_id,
          changes={"last_delivery": sub.end_date, "orders_cancelled": cancelled})
    return sub


def update_subscription(db: Session, ctx: AccessContext, sub_id: uuid.UUID, data: SubscriptionUpdate
                        ) -> ServiceSubscription:
    """Changes apply from the first date whose cut-off has not passed; already-locked deliveries are kept."""
    sub = _resident_sub(db, ctx, sub_id)
    item = db.get(ServiceCatalogItem, sub.catalog_item_id)
    earliest = earliest_changeable_date(db, item.provider, sub.project_id)
    changes = data.model_dump(exclude_unset=True, exclude={"expected_unit_total"})
    if "days_of_week" in changes and any(d not in range(7) for d in changes["days_of_week"] or []):
        raise ValidationFailed("days_of_week must be weekdays 0-6")
    if changes.get("end_date") and changes["end_date"] < earliest - timedelta(days=1):
        raise ValidationFailed(f"The end date cannot be before {(earliest - timedelta(days=1)).isoformat()}")
    old_qty = sub.quantity
    for k, v in changes.items():
        setattr(sub, k, sorted(set(v)) if k == "days_of_week" and v is not None else v)
    if sub.quantity != old_qty:
        check_fee(data.expected_unit_total, per_delivery_total(sub), "Each delivery")
    future = db.execute(select(ServiceOrder).where(ServiceOrder.subscription_id == sub.id,
                                                   ServiceOrder.status == "placed",
                                                   ServiceOrder.occurrence_date >= earliest).with_for_update()
                        ).scalars().all()
    for o in future:
        if not occurs_on(sub, o.occurrence_date, item.available_days):
            o.status, o.cancel_reason = "cancelled", "schedule_changed"
        else:
            _sync_order_quantity(db, o, sub, item)
    if sub.generated_through and sub.generated_through >= earliest:
        sub.generated_through = earliest - timedelta(days=1)
    db.flush()
    horizon = local_today(project_timezone(db, sub.project_id)) + timedelta(
        days=project_settings(db, sub.project_id).services.subscription_horizon_days)
    # revive/refresh dates from `earliest` (existing placed orders are kept; cancelled-by-change ones may return)
    generate_for_subscription(db, sub, horizon)
    for o in db.execute(select(ServiceOrder).where(ServiceOrder.subscription_id == sub.id,
                                                   ServiceOrder.status == "placed",
                                                   ServiceOrder.occurrence_date >= earliest)).scalars():
        _sync_order_quantity(db, o, sub, item)
    audit(db, ctx, "subscription.updated", "service_subscription", sub.id, project_id=sub.project_id,
          changes={**{k: str(v) for k, v in changes.items()}, "effective_from": earliest})
    return sub


def subscription_out(db: Session, sub: ServiceSubscription) -> dict[str, Any]:
    o = SubscriptionOut.model_validate(sub)
    item = db.get(ServiceCatalogItem, sub.catalog_item_id)
    o.item_name = item.name
    o.per_delivery_total = per_delivery_total(sub)
    pauses = _pauses(db, sub.id)
    o.pauses = [{"id": str(p.id), "type": p.pause_type, "start_date": p.start_date.isoformat(),
                 "end_date": p.end_date.isoformat() if p.end_date else None} for p in pauses]
    if sub.status in ("active", "paused"):
        d = local_today(project_timezone(db, sub.project_id))
        nxt = []
        for _ in range(62):
            if occurs_on(sub, d, item.available_days) and not _paused(pauses, d):
                nxt.append(d)
                if len(nxt) == 5:
                    break
            d += timedelta(days=1)
        o.next_deliveries = nxt
    return o.model_dump(mode="json")
