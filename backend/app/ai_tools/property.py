"""Property Management toolset: service requests, work orders, SLAs, assets, PM, AMC and DLP defects."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import func, or_, select

from app.ai_tools.actions import ActionSpec, Executed, Prepared, create_draft, register_action
from app.ai_tools.base import AITool, ToolContext, ToolKind, ToolResult, metric_card, record_card, table_card
from app.ai_tools.common import NoInput, StrictIn, pick, resolve_ref, today_for
from app.core.errors import ValidationFailed
from app.core.scope import AccessContext
from app.core.utils import utcnow
from app.modules.platform_core.models import User, Vendor
from app.modules.property import service as svc
from app.modules.property.models import AmcContract, Asset, DefectRecord, PmSchedule, ServiceRequest, WorkOrder
from app.modules.property.schemas import AssignIn, ServiceRequestIn, WorkOrderIn

SR_COLS = ["number", "title", "status", "priority", "category_name", "unit_number", "created_at",
           "resolution_due_at", "resolution_breached"]
WO_COLS = ["number", "title", "status", "priority", "assignee_name", "unit_number", "scheduled_start",
           "estimated_cost"]


def _sr_rows(tctx: ToolContext, stmt, limit: int = 25) -> list[dict[str, Any]]:
    return [pick(svc.sr_out(tctx.db, sr), SR_COLS + ["id"]) for sr in
            tctx.db.execute(stmt.limit(limit)).unique().scalars()]


# ===================================================================================================== READ


class MyRequestsIn(StrictIn):
    status: Literal["active", "all"] = Field("active", description="active = not yet resolved/closed")


def get_my_service_requests(tctx: ToolContext, a: MyRequestsIn) -> ToolResult:
    unit = tctx.maybe_unit("view_tickets")
    stmt = svc.list_service_requests(tctx.db, tctx.access, unit_id=unit.id if unit else None,
                                     project_id=tctx.project_filter("view_tickets"),
                                     status="active" if a.status == "active" else None)
    rows = _sr_rows(tctx, stmt)
    what = "open service requests" if a.status == "active" else "service requests"
    return ToolResult(ok=True, summary=f"{len(rows)} {what}" + (f" for unit {unit.unit_number}" if unit else ""),
                      data=rows, cards=[table_card(what.capitalize(), rows, SR_COLS[:6], link="/requests")])


class RefIn(StrictIn):
    reference: str = Field(description="Record number as shown to the user (e.g. SR-ALPHA-000012) or its id")


def get_service_request_details(tctx: ToolContext, a: RefIn) -> ToolResult:
    sr_id = resolve_ref(tctx.db, ServiceRequest, a.reference, number_col=ServiceRequest.number)
    d = svc.sr_detail(tctx.db, tctx.access, sr_id)
    data = pick(d, SR_COLS + ["id", "description", "responded_at", "resolved_at", "scheduled_at", "rating"])
    data["timeline"] = [pick(e, ["to_status", "note", "created_at"]) for e in d.get("events", [])][-10:]
    data["work_orders"] = [pick(w, ["number", "status", "assignee_name", "scheduled_start", "completed_at"])
                           for w in d.get("work_orders", [])]
    return ToolResult(ok=True, summary=f"{d['number']} is {d['status']}", data=data, cards=[record_card(
        f"{d['number']} · {d['title']}", pick(d, ["status", "priority", "category_name", "unit_number",
                                                   "resolution_due_at", "resolution_breached"]),
        link=f"/requests/{d['id']}", entity_type="service_request", entity_id=d["id"])])


class SearchRequestsIn(StrictIn):
    status: Literal["active", "open", "acknowledged", "assigned", "in_progress", "on_hold", "resolved", "closed",
                    "cancelled"] | None = None
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    category_code: str | None = Field(None, description="e.g. plumbing, electrical, carpentry, lift, housekeeping")
    breached_only: bool = False
    text: str | None = Field(None, max_length=100, description="Words in the title or the request number")


def search_service_requests(tctx: ToolContext, a: SearchRequestsIn) -> ToolResult:
    stmt = svc.list_service_requests(tctx.db, tctx.access, project_id=tctx.project_filter("view_tickets"),
                                     status=a.status, priority=a.priority, category_code=a.category_code,
                                     breached=a.breached_only or None, q=a.text)
    total = tctx.db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar_one()
    rows = _sr_rows(tctx, stmt)
    return ToolResult(ok=True, summary=f"{total} matching service requests (showing {len(rows)})",
                      data={"total": total, "rows": rows},
                      cards=[table_card("Service requests", rows, SR_COLS[:7], link="/requests")])


def get_sla_breaches(tctx: ToolContext, a: NoInput) -> ToolResult:
    stmt = svc.list_service_requests(tctx.db, tctx.access, project_id=tctx.project_filter("manage_tickets"),
                                     status="active", breached=True)
    rows = _sr_rows(tctx, stmt, 50)
    now = utcnow()
    at_risk = _sr_rows(tctx, svc.list_service_requests(
        tctx.db, tctx.access, project_id=tctx.project_filter("manage_tickets"), status="active").where(
        ServiceRequest.resolution_breached.is_(False), ServiceRequest.resolution_due_at.is_not(None),
        ServiceRequest.resolution_due_at <= now + timedelta(hours=4)), 25)
    return ToolResult(ok=True, label="verified",
                      summary=f"{len(rows)} open requests have breached SLA; {len(at_risk)} more are due within 4h",
                      data={"breached": rows, "due_within_4h": at_risk},
                      cards=[table_card("SLA breaches", rows, SR_COLS, link="/requests?breached=true",
                                        empty="No open SLA breaches.")])


class WorkOrdersIn(StrictIn):
    assigned_to_me: bool = Field(False, description="Only jobs assigned to the user personally")


def get_open_work_orders(tctx: ToolContext, a: WorkOrdersIn) -> ToolResult:
    if a.assigned_to_me:
        rows = svc.technician_jobs(tctx.db, tctx.access)
    else:
        stmt = svc.list_work_orders(tctx.db, tctx.access, project_id=tctx.project_filter("update_work_order"),
                                    status="active")
        rows = [svc.wo_out(tctx.db, w) for w in tctx.db.execute(stmt.limit(25)).unique().scalars()]
    rows = [pick(r, WO_COLS + ["id"]) for r in rows]
    return ToolResult(ok=True, summary=f"{len(rows)} active work orders", data=rows,
                      cards=[table_card("Active work orders", rows, WO_COLS, link="/work-orders")])


def get_team_workload(tctx: ToolContext, a: NoInput) -> ToolResult:
    project = tctx.project("assign_work_order")
    rows = [{"vendor_id": str(r["vendor_id"]), "name": r["name"], "kind": r["kind"],
             "services": ", ".join(r["services"]), "open_jobs": r["open_jobs"]}
            for r in svc.partner_workload(tctx.db, project.id)]
    return ToolResult(ok=True, label="calculated", summary=f"In-house team and {len(rows) - 1} vendors", data=rows,
                      cards=[table_card(f"Who can take jobs · {project.name}", rows,
                                        ["name", "kind", "services", "open_jobs"], label="calculated")])


class AssetSearchIn(StrictIn):
    search: str = Field(min_length=1, max_length=100, description="Asset code or part of its name, e.g. DG-1, lift")


def get_asset_details(tctx: ToolContext, a: AssetSearchIn) -> ToolResult:
    stmt = select(Asset).where(tctx.access.clause(Asset, "view_assets"),
                               or_(Asset.code.ilike(f"%{a.search}%"), Asset.name.ilike(f"%{a.search}%"))).limit(10)
    assets = tctx.db.execute(stmt).scalars().all()
    rows = []
    for x in assets:
        open_wos = tctx.db.execute(select(func.count()).where(
            WorkOrder.asset_id == x.id, WorkOrder.status.in_(svc.WO_ACTIVE))).scalar_one()
        rows.append({"id": str(x.id), "code": x.code, "name": x.name, "status": x.status,
                     "criticality": x.criticality, "warranty_end": x.warranty_end, "open_work_orders": open_wos})
    return ToolResult(ok=True, summary=f"{len(rows)} assets match '{a.search}'", data=rows,
                      cards=[table_card("Assets", rows, ["code", "name", "status", "criticality", "warranty_end",
                                                         "open_work_orders"], link="/assets")])


class DaysIn(StrictIn):
    days: int = Field(30, ge=1, le=365, description="Look-ahead window in days")


def get_upcoming_pm_schedules(tctx: ToolContext, a: DaysIn) -> ToolResult:
    today = today_for(tctx)
    stmt = select(PmSchedule, Asset.name).outerjoin(Asset, Asset.id == PmSchedule.asset_id).where(
        tctx.access.clause(PmSchedule, "view_assets"), PmSchedule.is_active.is_(True),
        PmSchedule.next_due_date <= today + timedelta(days=a.days)).order_by(PmSchedule.next_due_date).limit(50)
    rows = [{"id": str(p.id), "title": p.title, "asset": name, "frequency": p.frequency,
             "next_due_date": p.next_due_date, "overdue": p.next_due_date < today}
            for p, name in tctx.db.execute(stmt).all()]
    overdue = sum(1 for r in rows if r["overdue"])
    return ToolResult(ok=True, summary=f"{len(rows)} PM schedules due within {a.days} days ({overdue} overdue)",
                      data=rows, cards=[table_card("Preventive maintenance due", rows,
                                                   ["title", "asset", "frequency", "next_due_date", "overdue"],
                                                   link="/assets/pm")])


def get_expiring_amcs(tctx: ToolContext, a: DaysIn) -> ToolResult:
    today = today_for(tctx)
    stmt = select(AmcContract).where(tctx.access.clause(AmcContract, "view_assets"),
                                     AmcContract.status == "active",
                                     AmcContract.end_date <= today + timedelta(days=a.days)
                                     ).order_by(AmcContract.end_date)
    rows = [{"id": str(c.id), "title": c.title, "end_date": c.end_date, "days_left": (c.end_date - today).days,
             "contract_value": c.contract_value} for c in tctx.db.execute(stmt).scalars()]
    return ToolResult(ok=True, summary=f"{len(rows)} AMC contracts end within {a.days} days", data=rows,
                      cards=[table_card("Expiring AMCs", rows, ["title", "end_date", "days_left", "contract_value"],
                                        link="/assets/amc")])


def get_defect_summary(tctx: ToolContext, a: NoInput) -> ToolResult:
    base = tctx.access.clause(DefectRecord, "view_defects")
    by_status = dict(tctx.db.execute(select(DefectRecord.status, func.count()).where(base)
                                     .group_by(DefectRecord.status)).all())
    repeats = tctx.db.execute(select(func.count()).where(base, DefectRecord.is_repeat.is_(True))).scalar_one()
    by_cause = dict(tctx.db.execute(select(func.coalesce(DefectRecord.root_cause, "unclassified"), func.count())
                                    .where(base).group_by(DefectRecord.root_cause)).all())
    data = {"by_status": by_status, "repeat_defects": repeats, "by_root_cause": by_cause,
            "total": sum(by_status.values())}
    return ToolResult(ok=True, label="calculated", summary=f"{data['total']} DLP defect records", data=data,
                      cards=[metric_card("DLP defects", {"total": data["total"], "repeat": repeats, **by_status},
                                         link="/defects")])


def get_property_attention_items(tctx: ToolContext, a: NoInput) -> ToolResult:
    db, ctx = tctx.db, tctx.access
    pid = tctx.project_filter("manage_tickets")
    today = today_for(tctx)

    def count(stmt) -> int:
        return db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar_one()

    metrics = {
        "sla_breached": count(svc.list_service_requests(db, ctx, project_id=pid, status="active", breached=True)),
        "new_unacknowledged": count(svc.list_service_requests(db, ctx, project_id=pid, status="open")),
        "urgent_open": count(svc.list_service_requests(db, ctx, project_id=pid, status="active", priority="urgent")),
        "work_orders_unassigned": count(svc.list_work_orders(db, ctx, project_id=pid, status="open")),
        "work_orders_pending_approval": count(svc.list_work_orders(db, ctx, project_id=pid,
                                                                   status="pending_approval")),
    }
    if ctx.has_permission_anywhere("view_assets"):
        metrics["pm_overdue"] = db.execute(select(func.count()).where(
            ctx.clause(PmSchedule, "view_assets"), PmSchedule.is_active.is_(True),
            PmSchedule.next_due_date < today)).scalar_one()
        metrics["amc_expiring_30d"] = db.execute(select(func.count()).where(
            ctx.clause(AmcContract, "view_assets"), AmcContract.status == "active",
            AmcContract.end_date <= today + timedelta(days=30))).scalar_one()
    top = _sr_rows(tctx, svc.list_service_requests(db, ctx, project_id=pid, status="active", breached=True), 5)
    return ToolResult(ok=True, label="calculated",
                      summary=", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in metrics.items()),
                      data={"metrics": metrics, "oldest_breaches": top},
                      cards=[metric_card("Property — needs attention", metrics, link="/requests")])


# ===================================================================================================== DRAFTS


class SrDraftIn(StrictIn):
    title: str = Field(min_length=3, max_length=200, description="Short summary in the user's words")
    description: str = Field(min_length=3, max_length=5000)
    urgency: Literal["low", "normal", "urgent"] = "normal"
    category_code: str | None = Field(None, description="plumbing, electrical, carpentry, civil, lift, housekeeping, "
                                                        "pest_control, security or other; omit if unsure")
    preferred_slot_start: datetime | None = Field(None, description="ISO 8601 with timezone offset")
    preferred_slot_end: datetime | None = None


def _prepare_sr(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = ServiceRequestIn.model_validate(p)
    cat = svc.category_by_code(db, data.category_code) if data.category_code else svc.suggest_category(
        db, f"{data.title} {data.description}")
    from app.modules.platform_core.models import Unit

    unit = db.get(Unit, data.unit_id)
    ctx.require("create_ticket", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_tickets")
    params = data.model_dump(mode="json")
    params["category_code"] = cat.code
    return Prepared(params=params, summary=f"Raise a {cat.name.lower()} request for {unit.unit_number}: {data.title}",
                    preview={"unit": unit.unit_number, "category": cat.name, "urgency": data.resident_urgency,
                             "title": data.title, "description": data.description[:300]})


def _execute_sr(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    sr = svc.create_service_request(db, ctx, ServiceRequestIn.model_validate(p))
    return Executed("service_request", sr.id, {"number": sr.number, "status": sr.status, "priority": sr.priority},
                    message=f"Service request {sr.number} raised")


def create_service_request_draft(tctx: ToolContext, a: SrDraftIn) -> ToolResult:
    unit = tctx.unit("create_ticket")
    return create_draft(tctx, "property.create_service_request", {
        "unit_id": str(unit.id), "title": a.title, "description": a.description, "resident_urgency": a.urgency,
        "category_code": a.category_code, "preferred_slot_start": a.preferred_slot_start,
        "preferred_slot_end": a.preferred_slot_end})


class WoDraftIn(StrictIn):
    title: str = Field(min_length=3, max_length=200)
    service_request_reference: str | None = Field(None, description="Request number this work order resolves")
    scope: str | None = Field(None, max_length=2000)
    priority: Literal["low", "medium", "high", "urgent"] | None = None
    estimated_cost: Decimal = Field(Decimal("0"), ge=0)
    vendor_id: uuid.UUID | None = Field(None, description="In-house team or vendor id from get_team_workload")


def _prepare_wo(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    data = WorkOrderIn.model_validate(p)
    if data.service_request_id:
        sr = svc.get_sr(db, ctx, data.service_request_id)
        project_id, tower_id, unit_id, ref = sr.project_id, sr.tower_id, sr.unit_id, sr.number
    else:
        project_id, tower_id, unit_id, ref = data.project_id, None, None, None
    ctx.require("assign_work_order", project_id=project_id, tower_id=tower_id, unit_id=unit_id,
                visible_perm="view_tickets")
    level = svc._approval_level(db, project_id, data.estimated_cost)
    assignee = (db.get(Vendor, data.vendor_id).name if data.vendor_id and db.get(Vendor, data.vendor_id)
                else db.get(User, data.assignee_user_id).full_name if data.assignee_user_id else None)
    preview = {"title": data.title, "for_request": ref, "priority": data.priority, "estimated_cost":
               data.estimated_cost, "assignee": assignee,
               "approval": f"needs {level} approval" if level else "within your limit"}
    return Prepared(params=data.model_dump(mode="json"), preview=preview,
                    summary=f"Create work order '{data.title}'" + (f" for {ref}" if ref else "")
                    + (f", assigned to {assignee}" if assignee else ""))


def _execute_wo(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    wo = svc.create_work_order(db, ctx, WorkOrderIn.model_validate(p))
    status = "pending_approval" if wo.approval_id and wo.status == "pending_approval" else "executed"
    return Executed("work_order", wo.id, {"number": wo.number, "status": wo.status}, status=status,
                    message=f"Work order {wo.number} created ({wo.status})")


def create_work_order_draft(tctx: ToolContext, a: WoDraftIn) -> ToolResult:
    params: dict[str, Any] = {"title": a.title, "scope": a.scope, "priority": a.priority,
                              "estimated_cost": a.estimated_cost, "vendor_id": a.vendor_id}
    if a.service_request_reference:
        params["service_request_id"] = resolve_ref(tctx.db, ServiceRequest, a.service_request_reference,
                                                   number_col=ServiceRequest.number)
    else:
        params["project_id"] = tctx.project("assign_work_order").id
    return create_draft(tctx, "property.create_work_order", params)


class ReassignIn(StrictIn):
    work_order_reference: str = Field(description="Work order number (e.g. WO-ALPHA-000003) or id")
    vendor_id: uuid.UUID = Field(description="In-house team or vendor id from get_team_workload")


def _prepare_reassign(db, ctx: AccessContext, p: dict[str, Any]) -> Prepared:
    wo = svc.get_wo(db, ctx, uuid.UUID(p["work_order_id"]))
    ctx.require_on("assign_work_order", wo, visible_perm="view_tickets")
    data = AssignIn.model_validate({"vendor_id": p["vendor_id"]})
    vendor = db.get(Vendor, data.vendor_id)
    if vendor is None or not vendor.is_active:
        raise ValidationFailed("Unknown or inactive team or vendor")
    name = vendor.name
    return Prepared(params={"work_order_id": str(wo.id), "vendor_id": str(data.vendor_id)},
                    summary=f"Reassign {wo.number} to {name}",
                    preview={"work_order": wo.number, "title": wo.title, "status": wo.status, "new_assignee": name})


def _execute_reassign(db, ctx: AccessContext, p: dict[str, Any]) -> Executed:
    wo = svc.assign_work_order(db, ctx, uuid.UUID(p["work_order_id"]),
                               AssignIn(vendor_id=uuid.UUID(p["vendor_id"])))
    return Executed("work_order", wo.id, {"number": wo.number, "status": wo.status},
                    message=f"{wo.number} reassigned")


def reassign_work_order_draft(tctx: ToolContext, a: ReassignIn) -> ToolResult:
    wo_id = resolve_ref(tctx.db, WorkOrder, a.work_order_reference, number_col=WorkOrder.number)
    return create_draft(tctx, "property.reassign_work_order",
                        {"work_order_id": str(wo_id), "vendor_id": str(a.vendor_id)})


register_action(ActionSpec("property.create_service_request", "property", "create_ticket", "Raise service request",
                           _prepare_sr, _execute_sr, link="/requests/{id}"))
register_action(ActionSpec("property.create_work_order", "property", "assign_work_order", "Create work order",
                           _prepare_wo, _execute_wo, link="/work-orders/{id}"))
register_action(ActionSpec("property.reassign_work_order", "property", "assign_work_order", "Reassign work order",
                           _prepare_reassign, _execute_reassign, link="/work-orders/{id}"))

R, D = ToolKind.READ, ToolKind.DRAFT
TOOLS: list[AITool] = [
    AITool("get_my_service_requests", "Service requests (complaints/tickets) of the user's unit, or in the staff "
           "member's scope. Use for 'status of my complaint', 'my open requests'.", R, "view_tickets", MyRequestsIn,
           get_my_service_requests, ("request", "complaint", "ticket", "repair", "leak", "maintenance", "fix")),
    AITool("get_service_request_details", "Full status, SLA due times, timeline and linked work orders of one service "
           "request.", R, "view_tickets", RefIn, get_service_request_details),
    AITool("search_service_requests", "Filter service requests in the staff member's scope by status, priority, "
           "category, SLA breach or text.", R, "manage_tickets", SearchRequestsIn, search_service_requests),
    AITool("get_sla_breaches", "Open service requests that breached their SLA and those due within 4 hours.", R,
           "manage_tickets", NoInput, get_sla_breaches, ("sla", "breach", "overdue", "escalat")),
    AITool("get_open_work_orders", "Active work orders in scope, or only the user's own assigned jobs.", R,
           "update_work_order", WorkOrdersIn, get_open_work_orders, ("work order", "job", "jobs")),
    AITool("get_team_workload", "The in-house maintenance team and vendor firms with services and open job counts "
           "(use to pick who a job goes to).", R, "assign_work_order", NoInput, get_team_workload,
           ("technician", "workload", "staff load", "vendor", "in-house", "team")),
    AITool("get_asset_details", "Find assets by code or name with status, criticality, warranty and open work "
           "orders.", R, "view_assets", AssetSearchIn, get_asset_details),
    AITool("get_upcoming_pm_schedules", "Preventive maintenance schedules due within N days, including overdue.", R,
           "view_assets", DaysIn, get_upcoming_pm_schedules, ("preventive", "pm ", "pm schedule", "servicing due")),
    AITool("get_expiring_amcs", "Active AMC contracts ending within N days.", R, "view_assets", DaysIn,
           get_expiring_amcs, ("amc", "contract", "renewal")),
    AITool("get_defect_summary", "DLP defect records by status and root cause, with repeat count.", R, "view_defects",
           NoInput, get_defect_summary, ("defect", "dlp", "snag")),
    AITool("get_property_attention_items", "Counts of what needs attention now: breaches, unacknowledged and urgent "
           "requests, unassigned/pending-approval work orders, overdue PM, expiring AMCs.", R, "manage_tickets",
           NoInput, get_property_attention_items, ("attention", "today", "priorit", "briefing", "summary")),
    AITool("create_service_request_draft", "Prepare a service request for the user's unit. Creates a DRAFT the user "
           "must confirm; nothing is raised until they do.", D, "create_ticket", SrDraftIn,
           create_service_request_draft),
    AITool("create_work_order_draft", "Prepare a work order (optionally for a service request, optionally assigned). "
           "DRAFT only; approval thresholds apply on confirmation.", D, "assign_work_order", WoDraftIn,
           create_work_order_draft),
    AITool("reassign_work_order_draft", "Prepare reassignment of a work order to the in-house team or another vendor. "
           "DRAFT only.", D,
           "assign_work_order", ReassignIn, reassign_work_order_draft),
]
