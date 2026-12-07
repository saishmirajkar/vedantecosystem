"""Assets, downtime, preventive maintenance, AMC contracts, inspections, meter readings and DLP defects."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Conflict, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext, get_scoped_or_404
from app.core.utils import local_today, next_number, utcnow
from app.modules.notifications.service import notify
from app.modules.platform_core.models import CommonArea, MoveEvent, Project, Tower, Unit, Vendor
from app.modules.platform_core.recipients import users_with_permission
from app.modules.platform_core.service import project_timezone
from app.modules.property.models import (
    AmcContract,
    Asset,
    AssetCategory,
    AssetDowntimeLog,
    DefectRecord,
    Inspection,
    InspectionItem,
    MeterReading,
    PmSchedule,
    WorkOrder,
    WorkOrderEvent,
)
from app.modules.property.schemas import (
    AmcIn,
    AssetCategoryIn,
    AssetIn,
    AssetUpdate,
    DefectUpdate,
    DowntimeIn,
    InspectionCompleteIn,
    InspectionIn,
    InspectionItemIn,
    MeterReadingIn,
    PmScheduleIn,
    PmScheduleUpdate,
)

DEFAULT_ASSET_CATEGORIES = [
    ("lift", "Lifts"), ("dg", "DG sets"), ("pump", "Pumps"), ("stp", "Sewage treatment plant"),
    ("wtp", "Water treatment plant"), ("fire", "Fire safety"), ("hvac", "HVAC"), ("electrical", "Electrical panels"),
    ("cctv", "CCTV & access control"), ("gym", "Gym equipment"), ("pool", "Swimming pool plant"), ("other", "Other"),
]
FREQ_DAYS = {"daily": 1, "weekly": 7, "monthly": None, "quarterly": None, "yearly": None}


# ===================================================================================================== assets


def ensure_asset_categories(db: Session) -> None:
    existing = set(db.execute(select(AssetCategory.code)).scalars())
    for code, name in DEFAULT_ASSET_CATEGORIES:
        if code not in existing:
            db.add(AssetCategory(code=code, name=name))
    db.flush()


def asset_category(db: Session, code: str) -> AssetCategory:
    cat = db.execute(select(AssetCategory).where(AssetCategory.code == code)).scalar_one_or_none()
    if cat is None:
        if any(c[0] == code for c in DEFAULT_ASSET_CATEGORIES):
            ensure_asset_categories(db)
            return asset_category(db, code)
        raise ValidationFailed(f"Unknown asset category '{code}'")
    return cat


def create_asset_category(db: Session, ctx: AccessContext, data: AssetCategoryIn) -> AssetCategory:
    ctx.require_anywhere("manage_assets")
    if db.execute(select(AssetCategory.id).where(AssetCategory.code == data.code)).first():
        raise Conflict("Category code exists")
    c = AssetCategory(**data.model_dump())
    db.add(c)
    db.flush()
    return c


def create_asset(db: Session, ctx: AccessContext, data: AssetIn) -> Asset:
    ctx.require("manage_assets", project_id=data.project_id, tower_id=data.tower_id, visible_perm="view_assets")
    if data.tower_id and (t := db.get(Tower, data.tower_id)) is not None and t.project_id != data.project_id:
        raise ValidationFailed("Tower is in another project")
    if data.common_area_id and (a := db.get(CommonArea, data.common_area_id)) is not None and \
            a.project_id != data.project_id:
        raise ValidationFailed("Common area is in another project")
    if db.execute(select(Asset.id).where(Asset.project_id == data.project_id, Asset.code == data.code)).first():
        raise Conflict("An asset with this code exists in the project")
    payload = data.model_dump(exclude={"category_code"})
    asset = Asset(**payload, category_id=asset_category(db, data.category_code).id, created_by=ctx.user_id)
    db.add(asset)
    db.flush()
    audit(db, ctx, "asset.created", "asset", asset.id, project_id=data.project_id,
          changes=data.model_dump(mode="json"))
    return asset


def update_asset(db: Session, ctx: AccessContext, asset_id: uuid.UUID, data: AssetUpdate) -> Asset:
    asset = get_scoped_or_404(db, ctx, Asset, asset_id, "view_assets")
    ctx.require_on("manage_assets", asset)
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(asset, k, v)
    audit(db, ctx, "asset.updated", "asset", asset.id, project_id=asset.project_id,
          changes={k: str(v) for k, v in changes.items()})
    return asset


def asset_out(a: Asset) -> dict[str, Any]:
    from app.modules.property.schemas import AssetOut

    o = AssetOut.model_validate(a)
    o.category_code = a.category.code if a.category else None
    return o.model_dump(mode="json")


def start_downtime(db: Session, ctx: AccessContext, asset_id: uuid.UUID, data: DowntimeIn) -> AssetDowntimeLog:
    asset = get_scoped_or_404(db, ctx, Asset, asset_id, "view_assets")
    if not (ctx.can_on("manage_assets", asset) or ctx.can_on("update_work_order", asset)):
        ctx.require_on("manage_assets", asset)
    if db.execute(select(AssetDowntimeLog.id).where(AssetDowntimeLog.asset_id == asset.id,
                                                    AssetDowntimeLog.ended_at.is_(None))).first():
        raise Conflict("The asset already has open downtime")
    log = AssetDowntimeLog(asset_id=asset.id, project_id=asset.project_id, started_at=data.started_at or utcnow(),
                           reason=data.reason, work_order_id=data.work_order_id, recorded_by=ctx.user_id)
    db.add(log)
    asset.status = "down"
    db.flush()
    if asset.criticality in ("high", "critical"):
        notify(db, users_with_permission(db, "manage_assets", project_id=asset.project_id, include_company=False),
               title=f"{asset.name} is down", body=data.reason, category="asset", project_id=asset.project_id,
               priority="high", entity_type="asset", entity_id=asset.id)
    audit(db, ctx, "asset.down", "asset", asset.id, project_id=asset.project_id, changes={"reason": data.reason})
    return log


def end_downtime(db: Session, ctx: AccessContext, log_id: uuid.UUID) -> AssetDowntimeLog:
    log = get_scoped_or_404(db, ctx, AssetDowntimeLog, log_id, "view_assets")
    asset = db.get(Asset, log.asset_id)
    if not (ctx.can_on("manage_assets", asset) or ctx.can_on("update_work_order", asset)):
        ctx.require_on("manage_assets", asset)
    if log.ended_at:
        raise InvalidTransition("Downtime already ended")
    log.ended_at = utcnow()
    asset.status = "operational"
    audit(db, ctx, "asset.up", "asset", asset.id, project_id=asset.project_id)
    return log


def end_open_downtime(db: Session, asset_id: uuid.UUID, work_order_id: uuid.UUID) -> None:
    """Completing a work order on an asset closes downtime that the work order was opened for."""
    log = db.execute(select(AssetDowntimeLog).where(AssetDowntimeLog.asset_id == asset_id,
                                                    AssetDowntimeLog.ended_at.is_(None),
                                                    AssetDowntimeLog.work_order_id == work_order_id)
                     ).scalar_one_or_none()
    if log:
        log.ended_at = utcnow()
        asset = db.get(Asset, asset_id)
        asset.status = "operational"


def asset_uptime(db: Session, asset_id: uuid.UUID, start: datetime, end: datetime) -> float:
    total = (end - start).total_seconds()
    if total <= 0:
        return 100.0
    down = 0.0
    for log in db.execute(select(AssetDowntimeLog).where(AssetDowntimeLog.asset_id == asset_id,
                                                         AssetDowntimeLog.started_at < end)).scalars():
        s = max(log.started_at, start)
        e = min(log.ended_at or end, end)
        if e > s:
            down += (e - s).total_seconds()
    return round(100.0 * (1 - down / total), 2)


# ===================================================================================================== PM schedules


def _advance(d: date, s: PmSchedule) -> date:
    if s.frequency == "custom":
        return d + timedelta(days=s.interval_days or 30)
    days = FREQ_DAYS.get(s.frequency)
    if days:
        return d + timedelta(days=days)
    months = {"monthly": 1, "quarterly": 3, "yearly": 12}[s.frequency]
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    import calendar

    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def create_pm_schedule(db: Session, ctx: AccessContext, data: PmScheduleIn) -> PmSchedule:
    asset = get_scoped_or_404(db, ctx, Asset, data.asset_id, "view_assets")
    ctx.require_on("manage_pm_schedules", asset)
    s = PmSchedule(project_id=asset.project_id, **data.model_dump(), created_by=ctx.user_id)
    db.add(s)
    db.flush()
    audit(db, ctx, "pm_schedule.created", "pm_schedule", s.id, project_id=asset.project_id,
          changes=data.model_dump(mode="json"))
    return s


def update_pm_schedule(db: Session, ctx: AccessContext, sched_id: uuid.UUID, data: PmScheduleUpdate) -> PmSchedule:
    s = get_scoped_or_404(db, ctx, PmSchedule, sched_id, "view_assets")
    ctx.require_on("manage_pm_schedules", s)
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(s, k, v)
    audit(db, ctx, "pm_schedule.updated", "pm_schedule", s.id, project_id=s.project_id,
          changes=data.model_dump(mode="json", exclude_unset=True))
    return s


def generate_pm_work_orders(db: Session, as_of: date | None = None, project_id: uuid.UUID | None = None
                            ) -> dict[str, int]:
    """Create work orders for due PM occurrences. Idempotent: unique (pm_schedule_id, pm_due_date)."""
    stmt = select(PmSchedule).where(PmSchedule.is_active.is_(True)).with_for_update(skip_locked=True)
    if project_id:
        stmt = stmt.where(PmSchedule.project_id == project_id)
    created = skipped = 0
    for s in db.execute(stmt).scalars().all():
        today = as_of or local_today(project_timezone(db, s.project_id))
        guard = 0
        while s.next_due_date - timedelta(days=s.lead_days) <= today and guard < 60:
            guard += 1
            asset = db.get(Asset, s.asset_id)
            project = db.get(Project, s.project_id)
            try:
                with db.begin_nested():
                    wo = WorkOrder(number=next_number(db, f"wo:{project.code}", f"WO-{project.code}"),
                                   project_id=s.project_id, tower_id=asset.tower_id if asset else None,
                                   asset_id=s.asset_id, pm_schedule_id=s.id, pm_due_date=s.next_due_date, source="pm",
                                   title=f"PM: {s.title}", checklist=[{"item": i, "done": False} for i in s.checklist],
                                   assignee_user_id=s.default_assignee_id, vendor_id=s.default_vendor_id,
                                   status="assigned" if (s.default_assignee_id or s.default_vendor_id) else "open",
                                   priority="high" if asset and asset.criticality == "critical" else "medium")
                    db.add(wo)
                    db.flush()
                    db.add(WorkOrderEvent(work_order_id=wo.id, project_id=wo.project_id, to_status=wo.status,
                                          note=f"Generated from PM schedule (due {s.next_due_date.isoformat()})"))
                    db.flush()
                created += 1
                if wo.assignee_user_id:
                    notify(db, [wo.assignee_user_id], title=f"PM job {wo.number}", body=wo.title,
                           category="work_order", project_id=wo.project_id, link=f"/jobs/{wo.id}")
            except IntegrityError:
                skipped += 1
            s.next_due_date = _advance(s.next_due_date, s)
    db.flush()
    return {"created": created, "skipped": skipped}


# ===================================================================================================== AMC


def create_amc(db: Session, ctx: AccessContext, data: AmcIn) -> AmcContract:
    ctx.require("manage_pm_schedules", project_id=data.project_id, visible_perm="view_assets")
    if db.get(Vendor, data.vendor_id) is None:
        raise ValidationFailed("Unknown vendor")
    c = AmcContract(**data.model_dump(), created_by=ctx.user_id)
    db.add(c)
    db.flush()
    audit(db, ctx, "amc.created", "amc_contract", c.id, project_id=data.project_id,
          changes=data.model_dump(mode="json"))
    return c


def amc_reminders(db: Session, today: date | None = None) -> dict[str, int]:
    today = today or date.today()
    reminded = expired = 0
    for c in db.execute(select(AmcContract).where(AmcContract.status == "active")
                        .with_for_update(skip_locked=True)).scalars().all():
        if c.end_date < today:
            c.status = "expired"
            expired += 1
            continue
        if c.reminder_sent_on is None and c.end_date - timedelta(days=c.renewal_reminder_days) <= today:
            notify(db, users_with_permission(db, "manage_pm_schedules", project_id=c.project_id,
                                             include_company=False),
                   title=f"AMC renewal due: {c.title}", body=f"Ends on {c.end_date.isoformat()}", category="asset",
                   project_id=c.project_id, priority="high", entity_type="amc_contract", entity_id=c.id)
            c.reminder_sent_on = today
            reminded += 1
    db.flush()
    return {"reminded": reminded, "expired": expired}


# ===================================================================================================== inspections


def create_inspection(db: Session, ctx: AccessContext, data: InspectionIn) -> Inspection:
    tower_id = data.tower_id
    if data.unit_id:
        unit = db.get(Unit, data.unit_id)
        if unit is None or unit.project_id != data.project_id:
            raise NotFound()
        tower_id = unit.tower_id
    ctx.require("manage_inspections", project_id=data.project_id, tower_id=tower_id, unit_id=data.unit_id,
                visible_perm="view_tickets")
    if data.move_event_id:
        me = db.get(MoveEvent, data.move_event_id)
        if me is None or me.unit_id != data.unit_id:
            raise ValidationFailed("Move event does not belong to the unit")
    insp = Inspection(project_id=data.project_id, tower_id=tower_id, unit_id=data.unit_id,
                      common_area_id=data.common_area_id, move_event_id=data.move_event_id,
                      inspection_type=data.inspection_type, title=data.title, scheduled_date=data.scheduled_date,
                      inspector_id=data.inspector_id or ctx.user_id, created_by=ctx.user_id)
    db.add(insp)
    db.flush()
    for item in data.checklist:
        db.add(InspectionItem(inspection_id=insp.id, project_id=insp.project_id, item=item, result="na"))
    db.flush()
    db.refresh(insp)
    audit(db, ctx, "inspection.created", "inspection", insp.id, project_id=insp.project_id)
    return insp


def record_inspection_item(db: Session, ctx: AccessContext, inspection_id: uuid.UUID, data: InspectionItemIn
                           ) -> Inspection:
    insp = get_scoped_or_404(db, ctx, Inspection, inspection_id, "manage_inspections")
    if insp.status == "completed":
        raise InvalidTransition("The inspection is completed")
    item = next((i for i in insp.items if i.item == data.item), None)
    if item is None:
        item = InspectionItem(inspection_id=insp.id, project_id=insp.project_id, item=data.item)
        db.add(item)
    item.result, item.notes, item.photo_attachment_id = data.result, data.notes, data.photo_attachment_id
    insp.status = "in_progress"
    db.flush()
    if data.result == "issue" and data.create_work_order and item.work_order_id is None:
        ctx.require_on("assign_work_order", insp)
        project = db.get(Project, insp.project_id)
        wo = WorkOrder(number=next_number(db, f"wo:{project.code}", f"WO-{project.code}"), project_id=insp.project_id,
                       tower_id=insp.tower_id, unit_id=insp.unit_id, inspection_item_id=item.id, source="inspection",
                       title=f"{insp.title}: {data.item}", scope=data.notes, status="open", created_by=ctx.user_id)
        db.add(wo)
        db.flush()
        db.add(WorkOrderEvent(work_order_id=wo.id, project_id=wo.project_id, to_status="open", actor_id=ctx.user_id,
                              note="Raised from inspection"))
        item.work_order_id = wo.id
    db.flush()
    db.refresh(insp)
    return insp


def complete_inspection(db: Session, ctx: AccessContext, inspection_id: uuid.UUID, data: InspectionCompleteIn
                        ) -> Inspection:
    insp = get_scoped_or_404(db, ctx, Inspection, inspection_id, "manage_inspections")
    if insp.status == "completed":
        raise InvalidTransition("Already completed")
    pending = [i.item for i in insp.items if i.result == "na" and not i.notes]
    issues = [i for i in insp.items if i.result == "issue"]
    insp.status = "completed"
    insp.completed_at = utcnow()
    insp.summary = data.summary or f"{len(issues)} issue(s); {len(pending)} item(s) not checked"
    audit(db, ctx, "inspection.completed", "inspection", insp.id, project_id=insp.project_id,
          changes={"issues": len(issues)})
    return insp


# ===================================================================================================== meters


def record_meter_reading(db: Session, ctx: AccessContext, data: MeterReadingIn) -> MeterReading:
    from app.modules.platform_core.service import project_settings

    ctx.require("record_meter_readings", project_id=data.project_id, visible_perm="view_assets")
    if data.unit_id and ((u := db.get(Unit, data.unit_id)) is None or u.project_id != data.project_id):
        raise ValidationFailed("Unit is in another project")
    at = data.reading_at or utcnow()
    if at > utcnow() + timedelta(minutes=5):
        raise ValidationFailed("Reading time cannot be in the future")
    prev_rows = db.execute(select(MeterReading).where(
        MeterReading.project_id == data.project_id, MeterReading.meter_type == data.meter_type,
        MeterReading.meter_ref == data.meter_ref, MeterReading.reading_at < at)
        .order_by(MeterReading.reading_at.desc()).limit(6)).scalars().all()
    r = MeterReading(project_id=data.project_id, unit_id=data.unit_id, asset_id=data.asset_id,
                     meter_type=data.meter_type, meter_ref=data.meter_ref, reading_value=data.reading_value,
                     reading_at=at, recorded_by=ctx.user_id)
    if prev_rows:
        r.consumption = data.reading_value - prev_rows[0].reading_value
        history = [p.consumption for p in prev_rows if p.consumption is not None and p.consumption >= 0][:5]
        factor = project_settings(db, data.project_id).property.meter_anomaly_factor
        if r.consumption < 0:
            r.is_anomaly, r.anomaly_reason = True, "Reading is lower than the previous reading (reset or typo?)"
        elif len(history) >= 3:
            avg = sum(history, Decimal("0")) / len(history)
            if avg > 0 and r.consumption > avg * factor:
                r.is_anomaly = True
                r.anomaly_reason = f"Consumption {r.consumption} is over {factor}x the recent average {avg:.1f}"
    db.add(r)
    db.flush()
    if r.is_anomaly:
        notify(db, users_with_permission(db, "manage_assets", project_id=data.project_id, include_company=False),
               title=f"Meter anomaly: {data.meter_ref}", body=r.anomaly_reason, category="asset",
               project_id=data.project_id, priority="high")
    return r


# ===================================================================================================== defects


def update_defect(db: Session, ctx: AccessContext, defect_id: uuid.UUID, data: DefectUpdate) -> DefectRecord:
    d = get_scoped_or_404(db, ctx, DefectRecord, defect_id, "view_defects")
    ctx.require_on("manage_defects", d)
    changes = data.model_dump(exclude_unset=True)
    if "contractor_vendor_id" in changes and changes["contractor_vendor_id"] and \
            db.get(Vendor, changes["contractor_vendor_id"]) is None:
        raise ValidationFailed("Unknown contractor")
    for k, v in changes.items():
        setattr(d, k, v)
    if changes.get("status") == "resolved":
        d.resolved_at = utcnow()
    audit(db, ctx, "defect.updated", "defect", d.id, project_id=d.project_id,
          changes={k: str(v) for k, v in changes.items()})
    return d
