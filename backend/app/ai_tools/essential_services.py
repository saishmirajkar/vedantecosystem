"""Essential Services toolset: catalog, slots, orders, subscriptions (skip, vacation, pause) and the day sheet."""

from __future__ import annotations

import uuid
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import func, select

from app.ai_tools.actions import ActionSpec, Executed, Prepared, create_draft, register_action
from app.ai_tools.base import AITool, ToolContext, ToolError, ToolKind, ToolResult, metric_card, table_card
from app.ai_tools.common import StrictIn, pick, today_for
from app.core.errors import NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.utils import money, tax_of
from app.modules.essential_services import service as svc
from app.modules.essential_services.models import (
    ServiceCatalogItem,
    ServiceOrder,
    ServiceProvider,
    ServiceSubscription,
)
from app.modules.essential_services.schemas import OrderIn, PauseIn, SubscriptionIn
from app.modules.platform_core.models import Unit

ORDER_COLS = ["number", "scheduled_date", "slot_label", "provider_name", "status", "total", "change_deadline"]
SUB_COLS = ["item_name", "quantity", "frequency", "status", "per_delivery_total", "next_deliveries"]


def _resident_unit(tctx: ToolContext) -> Unit:
    return tctx.unit("order_service")


def _sub(tctx: ToolContext, sub_id: uuid.UUID) -> ServiceSubscription:
    sub = tctx.db.get(ServiceSubscription, sub_id)
    if sub is None or not tctx.access.can("order_service", project_id=sub.project_id, unit_id=sub.unit_id):
        raise NotFound()
    return sub


# ===================================================================================================== READ


class CatalogIn(StrictIn):
    query: str | None = Field(None, max_length=100, description="Words in the item name, e.g. milk, laundry, water")
    category_code: str | None = Field(None, description="milk_dairy, newspaper, water_can, laundry, cleaning, "
                                                        "groceries, car_wash, ...")


def search_service_catalog(tctx: ToolContext, a: CatalogIn) -> ToolResult:
    unit = tctx.maybe_unit("order_service")
    project_id = unit.project_id if unit else tctx.project_filter("view_projects")
    items = svc.catalog(tctx.db, tctx.access, project_id, a.category_code, a.query)
    cols = ["name", "provider_name", "unit_of_measure", "price", "tax_rate", "is_visit", "subscribable",
            "available_days"]
    rows = [pick(svc.catalog_item_out(i), cols + ["id", "provider_id", "category_code"]) for i in items[:30]]
    return ToolResult(ok=True, summary=f"{len(rows)} catalog items" + (f" for '{a.query}'" if a.query else ""),
                      data=rows, cards=[table_card("Service catalog", rows, cols[:6], link="/services")])


class SlotsIn(StrictIn):
    catalog_item_id: uuid.UUID = Field(description="Item id from search_service_catalog")
    day: date


def get_available_slots(tctx: ToolContext, a: SlotsIn) -> ToolResult:
    unit = _resident_unit(tctx)
    item = tctx.db.get(ServiceCatalogItem, a.catalog_item_id)
    if item is None:
        raise NotFound()
    slots = svc.available_slots(tctx.db, tctx.access, unit.project_id, item.provider_id, a.day, item.id)
    rows = [{"slot_id": str(s["id"]), "start_time": s["start_time"], "end_time": s["end_time"],
             "remaining": s["remaining"], "available": s["available"]} for s in slots]
    free = [r for r in rows if r["available"]]
    summary = (f"{len(free)} bookable slots for {item.name} on {a.day}" if rows else
               f"{item.name} has no time slots on {a.day}; order without a slot")
    return ToolResult(ok=True, summary=summary, data=rows,
                      cards=[table_card(f"{item.name} · {a.day}", free, ["start_time", "end_time", "remaining"],
                                        empty="No bookable slots.")])


class OrdersIn(StrictIn):
    scope: Literal["upcoming", "recent"] = "upcoming"


def get_my_orders(tctx: ToolContext, a: OrdersIn) -> ToolResult:
    unit = tctx.maybe_unit("order_service")
    stmt = svc.orders_stmt(tctx.db, tctx.access)
    if unit:
        stmt = stmt.where(ServiceOrder.unit_id == unit.id)
    today = today_for(tctx)
    if a.scope == "upcoming":
        stmt = stmt.where(ServiceOrder.scheduled_date >= today,
                          ServiceOrder.status.in_(("placed", "accepted", "out_for_delivery")))
        stmt = stmt.order_by(None).order_by(ServiceOrder.scheduled_date, ServiceOrder.created_at)
    else:
        stmt = stmt.where(ServiceOrder.scheduled_date >= today - timedelta(days=14))
        stmt = stmt.order_by(None).order_by(ServiceOrder.scheduled_date.desc())
    rows = []
    for o in tctx.db.execute(stmt.limit(25)).unique().scalars():
        out = svc.order_out(tctx.db, o)
        rows.append(pick(out, ORDER_COLS + ["id"]) | {"items": [f"{i['quantity']} × {i['item_name']}"
                                                                for i in out.get("items", [])]})
    return ToolResult(ok=True, summary=f"{len(rows)} {a.scope} service orders", data=rows,
                      cards=[table_card(f"Service orders ({a.scope})", rows, ORDER_COLS[:6], link="/services/orders")])


def get_my_subscriptions(tctx: ToolContext, a: StrictIn) -> ToolResult:
    unit = tctx.maybe_unit("order_service")
    stmt = svc.subscriptions_stmt(tctx.db, tctx.access).where(
        ServiceSubscription.status.in_(("active", "paused")))
    if unit:
        stmt = stmt.where(ServiceSubscription.unit_id == unit.id)
    rows = []
    for s in tctx.db.execute(stmt.limit(25)).scalars():
        out = svc.subscription_out(tctx.db, s)
        rows.append(pick(out, SUB_COLS + ["id", "days_of_week", "start_date", "end_date", "pauses"]))
    return ToolResult(ok=True, summary=f"{len(rows)} active or paused subscriptions", data=rows,
                      cards=[table_card("Subscriptions", rows, SUB_COLS, link="/services/subscriptions")])


class DayIn(StrictIn):
    day: date | None = Field(None, description="Defaults to today")


def get_todays_deliveries(tctx: ToolContext, a: DayIn) -> ToolResult:
    project = tctx.project("fulfil_service_order")
    day = a.day or today_for(tctx, project.id)
    sheet = svc.day_sheet(tctx.db, tctx.access, project.id, day)
    data = {"date": day, "item_totals": sheet["item_totals"], "by_status": sheet["by_status"],
            "orders": len(sheet["orders"])}
    return ToolResult(ok=True, label="calculated", summary=f"{data['orders']} orders for {day} in {project.name}",
                      data=data, cards=[metric_card(f"Day sheet · {day}", {**sheet["by_status"],
                                                                           **sheet["item_totals"]},
                                                    link="/desk/day-sheet")])


class PerfIn(StrictIn):
    days: int = Field(30, ge=1, le=365)


def get_provider_performance(tctx: ToolContext, a: PerfIn) -> ToolResult:
    since = today_for(tctx) - timedelta(days=a.days)
    stmt = select(ServiceProvider.name, func.count(ServiceOrder.id),
                  func.count(ServiceOrder.id).filter(ServiceOrder.status.in_(("delivered", "confirmed"))),
                  func.count(ServiceOrder.id).filter(ServiceOrder.status == "failed"),
                  func.avg(ServiceOrder.rating)).join(ServiceOrder, ServiceOrder.provider_id == ServiceProvider.id) \
        .where(tctx.access.clause(ServiceOrder, "manage_service_catalog"), ServiceOrder.scheduled_date >= since,
               ServiceOrder.status != "cancelled").group_by(ServiceProvider.name)
    rows = [{"provider": n, "orders": total, "delivered": ok, "failed": failed,
             "delivery_rate": round(ok / total * 100, 1) if total else None,
             "avg_rating": round(float(r), 2) if r is not None else None}
            for n, total, ok, failed, r in tctx.db.execute(stmt).all()]
    return ToolResult(ok=True, label="calculated", summary=f"Provider performance over {a.days} days", data=rows,
                      cards=[table_card("Provider performance", rows, ["provider", "orders", "delivery_rate",
                                                                       "failed", "avg_rating"], label="calculated")])


# ===================================================================================================== DRAFTS


class OrderLine(StrictIn):
    catalog_item_id: uuid.UUID
    quantity: Decimal = Field(gt=0, le=1000)


class OrderDraftIn(StrictIn):
    items: list[OrderLine] = Field(min_length=1, max_length=20, description="All from the same provider")
    scheduled_date: date
    slot_id: uuid.UUID | None = Field(None, description="Required for visit services that have slots")
    instructions: str | None = Field(None, max_length=255)


def _prepare_order(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = OrderIn.model_validate(p)
    unit = db.get(Unit, data.unit_id)
    ctx.require("order_service", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_units")
    items = {i.id: i for i in db.execute(select(ServiceCatalogItem).where(
        ServiceCatalogItem.id.in_([x.catalog_item_id for x in data.items]))).scalars()}
    if len(items) != len(data.items):
        raise ValidationFailed("One or more items are not in the catalog")
    _lines, subtotal, tax, total = svc._price_lines(
        [(items[x.catalog_item_id], x.quantity, items[x.catalog_item_id].price, items[x.catalog_item_id].tax_rate)
         for x in data.items])
    names = ", ".join(f"{x.quantity.normalize()} × {items[x.catalog_item_id].name}" for x in data.items)
    params = data.model_dump(mode="json") | {"expected_total": str(total)}
    return Prepared(params=params, summary=f"Order {names} for {data.scheduled_date:%a %d %b}, total {total}",
                    preview={"unit": unit.unit_number, "items": names, "date": data.scheduled_date,
                             "subtotal": subtotal, "tax": tax, "total": total,
                             "provider": items[data.items[0].catalog_item_id].provider.name})


def _execute_order(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    o = svc.create_order(db, ctx, OrderIn.model_validate(p))
    return Executed("service_order", o.id, pick(svc.order_out(db, o), ORDER_COLS),
                    message=f"Order {o.number} placed for {o.scheduled_date}")


def create_service_order_draft(tctx: ToolContext, a: OrderDraftIn) -> ToolResult:
    unit = _resident_unit(tctx)
    return create_draft(tctx, "services.create_order", {
        "unit_id": str(unit.id), "items": [i.model_dump(mode="json") for i in a.items],
        "scheduled_date": a.scheduled_date, "slot_id": a.slot_id, "instructions": a.instructions})


class SubscriptionDraftIn(StrictIn):
    catalog_item_id: uuid.UUID
    quantity: Decimal = Field(gt=0, le=1000)
    frequency: Literal["daily", "alternate_days", "weekly", "fortnightly", "monthly", "custom"] = "daily"
    days_of_week: list[int] = Field(default_factory=list, description="0=Monday..6=Sunday, for weekly")
    interval_days: int | None = Field(None, ge=2, le=90, description="Only for custom frequency")
    start_date: date
    end_date: date | None = None
    preferred_slot_start: time | None = None
    instructions: str | None = Field(None, max_length=255)


def _prepare_subscription(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = SubscriptionIn.model_validate(p)
    unit = db.get(Unit, data.unit_id)
    ctx.require("order_service", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_units")
    item = db.get(ServiceCatalogItem, data.catalog_item_id)
    if item is None or not item.is_active or not item.subscribable:
        raise ValidationFailed("That item cannot be subscribed to")
    line = money(data.quantity * item.price)
    per = money(line + tax_of(line, item.tax_rate))
    params = data.model_dump(mode="json") | {"expected_unit_total": str(per)}
    return Prepared(params=params,
                    summary=f"Subscribe to {data.quantity.normalize()} × {item.name}, {data.frequency.replace('_', ' ')}"
                            f", from {data.start_date:%d %b}, {per} per delivery",
                    preview={"item": item.name, "quantity": data.quantity, "frequency": data.frequency,
                             "days_of_week": data.days_of_week, "start_date": data.start_date,
                             "end_date": data.end_date, "per_delivery_total": per, "unit": unit.unit_number})


def _execute_subscription(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    sub = svc.create_subscription(db, ctx, SubscriptionIn.model_validate(p))
    return Executed("service_subscription", sub.id, pick(svc.subscription_out(db, sub), SUB_COLS),
                    message="Subscription started")


def create_subscription_draft(tctx: ToolContext, a: SubscriptionDraftIn) -> ToolResult:
    unit = _resident_unit(tctx)
    return create_draft(tctx, "services.create_subscription", {"unit_id": str(unit.id), **a.model_dump(mode="json")})


class PauseDraftIn(StrictIn):
    subscription_id: uuid.UUID
    start_date: date
    end_date: date | None = Field(None, description="Omit to pause until resumed")


class VacationDraftIn(StrictIn):
    start_date: date
    end_date: date
    subscription_ids: list[uuid.UUID] = Field(default_factory=list, description="Omit for all active subscriptions")


class SkipDraftIn(StrictIn):
    subscription_id: uuid.UUID
    delivery_date: date | None = Field(None, description="Delivery date to skip; omit for the next changeable one")


def _pause_kind(kind: str):
    def prepare(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
        ids = [uuid.UUID(x) for x in p["subscription_ids"]]
        pause = PauseIn.model_validate({"start_date": p["start_date"], "end_date": p.get("end_date")})
        names = []
        for sid in ids:
            sub = db.get(ServiceSubscription, sid)
            if sub is None or not ctx.can("order_service", project_id=sub.project_id, unit_id=sub.unit_id):
                raise NotFound()
            if sub.status not in ("active", "paused"):
                raise ValidationFailed("That subscription is not active")
            item = db.get(ServiceCatalogItem, sub.catalog_item_id)
            earliest = svc.earliest_changeable_date(db, item.provider, sub.project_id)
            if pause.start_date < earliest:
                raise ValidationFailed(f"{item.name}: changes are possible from {earliest.isoformat()}")
            names.append(item.name)
        span = (f"on {pause.start_date:%a %d %b}" if kind == "skip" else
                f"from {pause.start_date:%d %b}" + (f" to {pause.end_date:%d %b}" if pause.end_date else
                                                     " until you resume"))
        verb = {"skip": "Skip", "vacation": "Vacation hold for", "pause": "Pause"}[kind]
        return Prepared(params={"subscription_ids": [str(i) for i in ids], **pause.model_dump(mode="json")},
                        summary=f"{verb} {', '.join(names)} {span}",
                        preview={"subscriptions": names, "kind": kind, "start_date": pause.start_date,
                                 "end_date": pause.end_date})

    def execute(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
        pause = PauseIn.model_validate({"start_date": p["start_date"], "end_date": p.get("end_date")})
        last = None
        for sid in p["subscription_ids"]:
            last = svc.pause_subscription(db, ctx, uuid.UUID(sid), kind, pause)
        return Executed("service_subscription", last.id if last else None,
                        {"subscriptions": len(p["subscription_ids"]), "kind": kind},
                        message=f"{kind.capitalize()} applied")

    return prepare, execute


def pause_subscription_draft(tctx: ToolContext, a: PauseDraftIn) -> ToolResult:
    _sub(tctx, a.subscription_id)
    return create_draft(tctx, "services.pause_subscription", {
        "subscription_ids": [str(a.subscription_id)], "start_date": a.start_date, "end_date": a.end_date})


def set_vacation_mode_draft(tctx: ToolContext, a: VacationDraftIn) -> ToolResult:
    unit = _resident_unit(tctx)
    ids = [s.id for s in (_sub(tctx, i) for i in a.subscription_ids)] if a.subscription_ids else list(
        tctx.db.execute(select(ServiceSubscription.id).where(
            ServiceSubscription.unit_id == unit.id, ServiceSubscription.status == "active")).scalars())
    if not ids:
        raise ToolError("There are no active subscriptions to hold.")
    return create_draft(tctx, "services.vacation", {"subscription_ids": [str(i) for i in ids],
                                                    "start_date": a.start_date, "end_date": a.end_date})


def skip_next_delivery_draft(tctx: ToolContext, a: SkipDraftIn) -> ToolResult:
    sub = _sub(tctx, a.subscription_id)
    day = a.delivery_date
    if day is None:
        item = tctx.db.get(ServiceCatalogItem, sub.catalog_item_id)
        earliest = svc.earliest_changeable_date(tctx.db, item.provider, sub.project_id)
        out = svc.subscription_out(tctx.db, sub)
        upcoming = [date.fromisoformat(d) if isinstance(d, str) else d for d in out.get("next_deliveries") or []]
        day = next((d for d in upcoming if d >= earliest), None)
        if day is None:
            raise ToolError("No upcoming delivery can still be changed.")
    return create_draft(tctx, "services.skip", {"subscription_ids": [str(sub.id)], "start_date": day,
                                                "end_date": day})


for action_type, title, kind in (("services.pause_subscription", "Pause subscription", "pause"),
                                 ("services.vacation", "Vacation hold", "vacation"),
                                 ("services.skip", "Skip delivery", "skip")):
    prep, exe = _pause_kind(kind)
    register_action(ActionSpec(action_type, "essential_services", "order_service", title, prep, exe,
                               link="/services/subscriptions"))
register_action(ActionSpec("services.create_order", "essential_services", "order_service", "Service order",
                           _prepare_order, _execute_order, link="/services/orders"))
register_action(ActionSpec("services.create_subscription", "essential_services", "order_service", "Subscription",
                           _prepare_subscription, _execute_subscription, link="/services/subscriptions"))

R, D = ToolKind.READ, ToolKind.DRAFT
TOOLS: list[AITool] = [
    AITool("search_service_catalog", "Daily-need services offered in the user's project (milk, newspaper, water, "
           "laundry, cleaning...) with price, tax and whether a subscription is possible.", R, "view_projects",
           CatalogIn, search_service_catalog, ("catalog", "milk", "newspaper", "laundry", "water", "service")),
    AITool("get_available_slots", "Time slots for a visit service on a date (with remaining capacity).", R,
           "order_service", SlotsIn, get_available_slots),
    AITool("get_my_orders", "The unit's upcoming or recent service orders with status and change deadline.", R,
           "order_service", OrdersIn, get_my_orders, ("order", "deliver", "delivery")),
    AITool("get_my_subscriptions", "The unit's active/paused subscriptions with next deliveries and pauses.", R,
           "order_service", StrictIn, get_my_subscriptions, ("subscription", "subscribe", "daily milk", "vacation")),
    AITool("get_todays_deliveries", "Staff day sheet: orders and item totals for a date in the project.", R,
           "fulfil_service_order", DayIn, get_todays_deliveries, ("day sheet", "deliveries today", "today")),
    AITool("get_provider_performance", "Per-provider orders, delivery rate, failures and rating over N days.", R,
           "manage_service_catalog", PerfIn, get_provider_performance, ("provider", "vendor performance")),
    AITool("create_service_order_draft", "Prepare a one-time service order (search the catalog and slots first). "
           "DRAFT only; total incl. tax is shown and billed only after confirmation and delivery.", D,
           "order_service", OrderDraftIn, create_service_order_draft),
    AITool("create_subscription_draft", "Prepare a recurring subscription. DRAFT only.", D, "order_service",
           SubscriptionDraftIn, create_subscription_draft),
    AITool("pause_subscription_draft", "Prepare a pause of one subscription for a range or until resumed. DRAFT "
           "only.", D, "order_service", PauseDraftIn, pause_subscription_draft),
    AITool("skip_next_delivery_draft", "Prepare skipping one delivery (the next changeable one by default). DRAFT "
           "only.", D, "order_service", SkipDraftIn, skip_next_delivery_draft),
    AITool("set_vacation_mode_draft", "Prepare a vacation hold for all (or chosen) subscriptions over a date range. "
           "DRAFT only.", D, "order_service", VacationDraftIn, set_vacation_mode_draft),
]
