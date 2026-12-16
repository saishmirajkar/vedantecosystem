"""Property management API."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.deps import get_ctx
from app.core.errors import Forbidden
from app.core.idempotency import run_idempotent
from app.core.scope import AccessContext, get_scoped_or_404
from app.core.utils import PageParams, paginate
from app.modules.property import assets_service as assets
from app.modules.property import service
from app.modules.property.models import (
    AmcContract,
    Asset,
    AssetCategory,
    AssetDowntimeLog,
    DefectRecord,
    Inspection,
    MeterReading,
    PmSchedule,
    SlaPolicy,
    TicketCategory,
)
from app.modules.property.schemas import (
    AmcIn,
    AmcOut,
    AssetCategoryIn,
    AssetCategoryOut,
    AssetIn,
    AssetUpdate,
    AssignIn,
    CommentIn,
    CommentOut,
    CompleteIn,
    ConfirmResolutionIn,
    DefectOut,
    DefectUpdate,
    DowntimeIn,
    DowntimeOut,
    InspectionCompleteIn,
    InspectionIn,
    InspectionItemIn,
    InspectionOut,
    MeterReadingIn,
    MeterReadingOut,
    NoteIn,
    PmScheduleIn,
    PmScheduleOut,
    PmScheduleUpdate,
    ServiceRequestIn,
    ServiceRequestUpdate,
    SlaPolicyIn,
    SlaPolicyOut,
    StartIn,
    TicketCategoryIn,
    TicketCategoryOut,
    TransitionIn,
    WorkOrderIn,
    WorkOrderUpdate,
)

router = APIRouter(tags=["property"])


# ------------------------------------------------------------------ categories & SLA
@router.get("/ticket-categories", response_model=list[TicketCategoryOut])
def list_ticket_categories(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    service.ensure_defaults(db)
    return db.execute(select(TicketCategory).where(TicketCategory.is_active.is_(True))
                      .order_by(TicketCategory.name)).scalars().all()


@router.post("/ticket-categories", response_model=TicketCategoryOut, status_code=201)
def create_ticket_category(data: TicketCategoryIn, ctx: AccessContext = Depends(get_ctx),
                           db: Session = Depends(get_db)):
    return service.create_category(db, ctx, data)


@router.get("/ticket-categories/suggest")
def suggest(text: str, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    cat = service.suggest_category(db, text)
    return {"category_code": cat.code, "category_name": cat.name,
            "priority": service.suggest_priority(cat, "normal", text)}


@router.get("/sla-policies", response_model=list[SlaPolicyOut])
def list_sla(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_anywhere("manage_tickets")
    service.ensure_defaults(db)
    stmt = select(SlaPolicy)
    if project_id:
        stmt = stmt.where((SlaPolicy.project_id == project_id) | SlaPolicy.project_id.is_(None))
    return db.execute(stmt.order_by(SlaPolicy.priority)).scalars().all()


@router.post("/sla-policies", response_model=SlaPolicyOut, status_code=201)
def save_sla(data: SlaPolicyIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_sla_policy(db, ctx, data)


# ------------------------------------------------------------------ service requests
@router.get("/service-requests")
def list_service_requests(project_id: uuid.UUID | None = None, unit_id: uuid.UUID | None = None,
                          status: str | None = None, priority: str | None = None, category: str | None = None,
                          breached: bool | None = None, mine: bool = False, q: str | None = None,
                          page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx),
                          db: Session = Depends(get_db)):
    stmt = service.list_service_requests(db, ctx, project_id=project_id, unit_id=unit_id, status=status,
                                         priority=priority, category_code=category, breached=breached, mine=mine, q=q)
    return paginate(db, stmt, page, lambda sr: service.sr_out(db, sr))


@router.post("/service-requests", status_code=201)
def create_service_request(data: ServiceRequestIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                           db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: service.sr_out(db, service.create_service_request(db, ctx, data)))


@router.get("/service-requests/{sr_id}")
def get_service_request(sr_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.sr_detail(db, ctx, sr_id)


@router.patch("/service-requests/{sr_id}")
def patch_service_request(sr_id: uuid.UUID, data: ServiceRequestUpdate, ctx: AccessContext = Depends(get_ctx),
                          db: Session = Depends(get_db)):
    return service.sr_out(db, service.update_service_request(db, ctx, sr_id, data))


@router.post("/service-requests/{sr_id}/transition")
def transition(sr_id: uuid.UUID, data: TransitionIn, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return service.sr_out(db, service.transition(db, ctx, sr_id, data))


@router.post("/service-requests/{sr_id}/confirm-resolution")
def confirm_resolution(sr_id: uuid.UUID, data: ConfirmResolutionIn, ctx: AccessContext = Depends(get_ctx),
                       db: Session = Depends(get_db)):
    return service.sr_out(db, service.confirm_resolution(db, ctx, sr_id, data))


@router.post("/service-requests/{sr_id}/comments", response_model=CommentOut, status_code=201)
def add_comment(sr_id: uuid.UUID, data: CommentIn, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    return service.add_comment(db, ctx, sr_id, data)


@router.get("/service-requests/{sr_id}/technicians")
def suggest_technicians(sr_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    sr = service.get_sr(db, ctx, sr_id)
    ctx.require_on("assign_work_order", sr)
    return service.suggest_technicians(db, sr.project_id, sr.category.code)


@router.get("/projects/{project_id}/work-order-assignees")
def work_order_assignees(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    """The in-house maintenance team and active vendor firms, with their open job counts in the project."""
    ctx.require("assign_work_order", project_id=project_id)
    return service.partner_workload(db, project_id)


# ------------------------------------------------------------------ work orders
@router.get("/work-orders")
def list_work_orders(project_id: uuid.UUID | None = None, status: str | None = None,
                     assignee_id: uuid.UUID | None = None, asset_id: uuid.UUID | None = None,
                     source: str | None = None, mine: bool = False, page: PageParams = Depends(),
                     ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = service.list_work_orders(db, ctx, project_id=project_id, status=status, assignee_id=assignee_id,
                                    asset_id=asset_id, source=source, mine=mine)
    return paginate(db, stmt, page, lambda w: service.wo_out(db, w))


@router.post("/work-orders", status_code=201)
def create_work_order(data: WorkOrderIn, request: Request, ctx: AccessContext = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    return run_idempotent(db, request, ctx.user_id, data,
                          lambda: service.wo_out(db, service.create_work_order(db, ctx, data)))


@router.get("/work-orders/{wo_id}")
def get_work_order(wo_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    from app.modules.property.models import WorkOrderEvent
    from app.modules.property.schemas import EventOut

    wo = service.get_wo(db, ctx, wo_id)
    out = service.wo_out(db, wo)
    out["events"] = [EventOut.model_validate(e).model_dump(mode="json") for e in db.execute(
        select(WorkOrderEvent).where(WorkOrderEvent.work_order_id == wo.id).order_by(WorkOrderEvent.created_at)
    ).scalars()]
    return out


@router.patch("/work-orders/{wo_id}")
def patch_work_order(wo_id: uuid.UUID, data: WorkOrderUpdate, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return service.wo_out(db, service.update_work_order(db, ctx, wo_id, data))


@router.post("/work-orders/{wo_id}/assign")
def assign_work_order(wo_id: uuid.UUID, data: AssignIn, ctx: AccessContext = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    return service.wo_out(db, service.assign_work_order(db, ctx, wo_id, data))


@router.post("/work-orders/{wo_id}/visit-otp")
def visit_otp(wo_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.send_visit_otp(db, ctx, wo_id)


@router.post("/work-orders/{wo_id}/start")
def start_work_order(wo_id: uuid.UUID, data: StartIn, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return service.wo_out(db, service.start_work_order(db, ctx, wo_id, data))


@router.post("/work-orders/{wo_id}/pause")
def pause_work_order(wo_id: uuid.UUID, data: NoteIn, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return service.wo_out(db, service.pause_work_order(db, ctx, wo_id, data.note))


@router.post("/work-orders/{wo_id}/complete")
def complete_work_order(wo_id: uuid.UUID, data: CompleteIn, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    return service.wo_out(db, service.complete_work_order(db, ctx, wo_id, data))


@router.post("/work-orders/{wo_id}/close")
def close_work_order(wo_id: uuid.UUID, data: NoteIn, ctx: AccessContext = Depends(get_ctx),
                     db: Session = Depends(get_db)):
    return service.wo_out(db, service.close_work_order(db, ctx, wo_id, data.note))


@router.post("/work-orders/{wo_id}/cancel")
def cancel_work_order(wo_id: uuid.UUID, data: NoteIn, ctx: AccessContext = Depends(get_ctx),
                      db: Session = Depends(get_db)):
    return service.wo_out(db, service.cancel_work_order(db, ctx, wo_id, data.note))


@router.get("/technician/jobs")
def technician_jobs(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_anywhere("update_work_order")
    return service.technician_jobs(db, ctx)


# ------------------------------------------------------------------ assets
@router.get("/asset-categories", response_model=list[AssetCategoryOut])
def list_asset_categories(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_anywhere("view_assets")
    assets.ensure_asset_categories(db)
    return db.execute(select(AssetCategory).order_by(AssetCategory.name)).scalars().all()


@router.post("/asset-categories", response_model=AssetCategoryOut, status_code=201)
def create_asset_category(data: AssetCategoryIn, ctx: AccessContext = Depends(get_ctx),
                          db: Session = Depends(get_db)):
    return assets.create_asset_category(db, ctx, data)


@router.get("/assets")
def list_assets(project_id: uuid.UUID | None = None, status: str | None = None, category: str | None = None,
                page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = ctx.apply(select(Asset), Asset, "view_assets")
    if project_id:
        stmt = stmt.where(Asset.project_id == project_id)
    if status:
        stmt = stmt.where(Asset.status == status)
    if category:
        stmt = stmt.join(AssetCategory, AssetCategory.id == Asset.category_id).where(AssetCategory.code == category)
    return paginate(db, stmt.order_by(Asset.code), page, assets.asset_out)


@router.post("/assets", status_code=201)
def create_asset(data: AssetIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return assets.asset_out(assets.create_asset(db, ctx, data))


@router.get("/assets/{asset_id}")
def get_asset(asset_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    a = get_scoped_or_404(db, ctx, Asset, asset_id, "view_assets")
    out = assets.asset_out(a)
    out["downtime"] = [DowntimeOut.model_validate(d).model_dump(mode="json") for d in db.execute(
        select(AssetDowntimeLog).where(AssetDowntimeLog.asset_id == a.id)
        .order_by(AssetDowntimeLog.started_at.desc()).limit(20)).scalars()]
    out["pm_schedules"] = [PmScheduleOut.model_validate(s).model_dump(mode="json") for s in db.execute(
        select(PmSchedule).where(PmSchedule.asset_id == a.id)).scalars()]
    return out


@router.patch("/assets/{asset_id}")
def patch_asset(asset_id: uuid.UUID, data: AssetUpdate, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    return assets.asset_out(assets.update_asset(db, ctx, asset_id, data))


@router.post("/assets/{asset_id}/downtime", response_model=DowntimeOut, status_code=201)
def asset_down(asset_id: uuid.UUID, data: DowntimeIn, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    return assets.start_downtime(db, ctx, asset_id, data)


@router.post("/asset-downtime/{log_id}/end", response_model=DowntimeOut)
def asset_up(log_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return assets.end_downtime(db, ctx, log_id)


# ------------------------------------------------------------------ PM & AMC
@router.get("/pm-schedules", response_model=list[PmScheduleOut])
def list_pm(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = ctx.apply(select(PmSchedule), PmSchedule, "view_assets")
    if project_id:
        stmt = stmt.where(PmSchedule.project_id == project_id)
    return db.execute(stmt.order_by(PmSchedule.next_due_date)).scalars().all()


@router.post("/pm-schedules", response_model=PmScheduleOut, status_code=201)
def create_pm(data: PmScheduleIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return assets.create_pm_schedule(db, ctx, data)


@router.patch("/pm-schedules/{sched_id}", response_model=PmScheduleOut)
def patch_pm(sched_id: uuid.UUID, data: PmScheduleUpdate, ctx: AccessContext = Depends(get_ctx),
             db: Session = Depends(get_db)):
    return assets.update_pm_schedule(db, ctx, sched_id, data)


@router.post("/pm-schedules/generate")
def generate_pm(project_id: uuid.UUID, as_of: date | None = None, ctx: AccessContext = Depends(get_ctx),
                db: Session = Depends(get_db)):
    ctx.require("manage_pm_schedules", project_id=project_id, visible_perm="view_assets")
    return assets.generate_pm_work_orders(db, as_of, project_id)


@router.get("/amc-contracts", response_model=list[AmcOut])
def list_amc(project_id: uuid.UUID | None = None, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    if not ctx.has_permission_anywhere("manage_pm_schedules"):
        raise Forbidden()
    stmt = ctx.apply(select(AmcContract), AmcContract, "view_assets")
    if project_id:
        stmt = stmt.where(AmcContract.project_id == project_id)
    return db.execute(stmt.order_by(AmcContract.end_date)).scalars().all()


@router.post("/amc-contracts", response_model=AmcOut, status_code=201)
def create_amc(data: AmcIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return assets.create_amc(db, ctx, data)


# ------------------------------------------------------------------ inspections, meters, defects
@router.get("/inspections", response_model=list[InspectionOut])
def list_inspections(project_id: uuid.UUID | None = None, status: str | None = None,
                     ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = ctx.apply(select(Inspection), Inspection, "manage_inspections")
    if project_id:
        stmt = stmt.where(Inspection.project_id == project_id)
    if status:
        stmt = stmt.where(Inspection.status == status)
    return db.execute(stmt.order_by(Inspection.scheduled_date.desc()).limit(200)).scalars().all()


@router.post("/inspections", response_model=InspectionOut, status_code=201)
def create_inspection(data: InspectionIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return assets.create_inspection(db, ctx, data)


@router.get("/inspections/{inspection_id}", response_model=InspectionOut)
def get_inspection(inspection_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return get_scoped_or_404(db, ctx, Inspection, inspection_id, "manage_inspections")


@router.post("/inspections/{inspection_id}/items", response_model=InspectionOut)
def inspection_item(inspection_id: uuid.UUID, data: InspectionItemIn, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    return assets.record_inspection_item(db, ctx, inspection_id, data)


@router.post("/inspections/{inspection_id}/complete", response_model=InspectionOut)
def complete_inspection(inspection_id: uuid.UUID, data: InspectionCompleteIn, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    return assets.complete_inspection(db, ctx, inspection_id, data)


@router.get("/meter-readings")
def list_meter_readings(project_id: uuid.UUID | None = None, meter_ref: str | None = None,
                        anomalies: bool = False, page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    if not (ctx.has_permission_anywhere("record_meter_readings") or ctx.has_permission_anywhere("view_assets")):
        raise Forbidden()
    sf = ctx.project_ids_for("view_assets")
    stmt = select(MeterReading)
    if sf is not None:
        stmt = stmt.where(MeterReading.project_id.in_(sf | (ctx.project_ids_for("record_meter_readings") or set())))
    if project_id:
        stmt = stmt.where(MeterReading.project_id == project_id)
    if meter_ref:
        stmt = stmt.where(MeterReading.meter_ref == meter_ref)
    if anomalies:
        stmt = stmt.where(MeterReading.is_anomaly.is_(True))
    return paginate(db, stmt.order_by(MeterReading.reading_at.desc()), page,
                    lambda r: MeterReadingOut.model_validate(r))


@router.post("/meter-readings", response_model=MeterReadingOut, status_code=201)
def create_meter_reading(data: MeterReadingIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return assets.record_meter_reading(db, ctx, data)


@router.get("/defects")
def list_defects(project_id: uuid.UUID | None = None, status: str | None = None, page: PageParams = Depends(),
                 ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_anywhere("view_defects")
    stmt = ctx.apply(select(DefectRecord), DefectRecord, "view_defects")
    if project_id:
        stmt = stmt.where(DefectRecord.project_id == project_id)
    if status:
        stmt = stmt.where(DefectRecord.status == status)
    return paginate(db, stmt.order_by(DefectRecord.created_at.desc()), page, lambda d: DefectOut.model_validate(d))


@router.patch("/defects/{defect_id}", response_model=DefectOut)
def patch_defect(defect_id: uuid.UUID, data: DefectUpdate, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    return assets.update_defect(db, ctx, defect_id, data)
