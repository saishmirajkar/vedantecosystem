"""Property management: service requests (SLA, escalation, DLP flagging) and work orders (approvals, technician
workflow with visit OTP, completion evidence).

Visibility rules:
* Grants with `view_tickets` see tickets in their scope (residents: their units; managers: their projects; owner:
  everything) plus tickets the user raised.
* Grants that only *work* orders (technicians, vendors: `update_work_order` without `manage_tickets` /
  `assign_work_order`) see only work orders assigned to them (or to their vendor) and the linked requests.
* Internal comments are hidden from residents.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from fastapi.encoders import jsonable_encoder as jsonable
from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Conflict, Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.ratelimit import hit
from app.core.scope import AccessContext, Grant, build_access_context
from app.core.security import constant_time_equals, random_numeric_code, sha256_hex
from app.core.utils import add_business_minutes, local_today, next_number, tz, utcnow
from app.modules.notifications.service import notify
from app.modules.platform_core.approvals import ApprovalHandler, register_handler, request_approval
from app.modules.platform_core.models import (
    ActionApproval,
    CommonArea,
    Project,
    StaffProfile,
    Unit,
    User,
    Vendor,
)
from app.modules.platform_core.recipients import unit_residents, users_with_permission
from app.modules.platform_core.service import project_settings, project_timezone
from app.modules.property.models import (
    Asset,
    DefectRecord,
    ServiceRequest,
    ServiceRequestComment,
    ServiceRequestEvent,
    SlaPolicy,
    TicketCategory,
    WorkOrder,
    WorkOrderEvent,
)
from app.modules.property.schemas import (
    AssignIn,
    CommentIn,
    CompleteIn,
    ConfirmResolutionIn,
    ServiceRequestIn,
    ServiceRequestUpdate,
    SlaPolicyIn,
    StartIn,
    TicketCategoryIn,
    TransitionIn,
    WorkOrderIn,
    WorkOrderUpdate,
)

PRIORITIES = ["low", "medium", "high", "urgent"]
DEFAULT_CATEGORIES: list[tuple[str, str, str, list[str]]] = [
    ("plumbing", "Plumbing", "medium", ["leak", "tap", "pipe", "drain", "flush", "toilet", "water", "geyser", "clog"]),
    ("electrical", "Electrical", "medium", ["light", "switch", "socket", "power", "fan", "mcb", "wiring", "electric"]),
    ("carpentry", "Carpentry", "low", ["door", "hinge", "wardrobe", "drawer", "lock", "cabinet", "window frame"]),
    ("civil", "Civil / Masonry", "medium", ["crack", "tile", "seepage", "dampness", "plaster", "wall", "ceiling"]),
    ("waterproofing", "Waterproofing", "high", ["seepage", "damp", "terrace leak", "water ingress"]),
    ("painting", "Painting", "low", ["paint", "peeling", "stain"]),
    ("hvac", "Air conditioning", "medium", ["ac", "air conditioner", "cooling", "hvac"]),
    ("lift", "Lift / Elevator", "high", ["lift", "elevator"]),
    ("housekeeping", "Housekeeping", "low", ["garbage", "cleaning", "dust", "smell", "litter"]),
    ("pest_control", "Pest control", "medium", ["pest", "cockroach", "termite", "rat", "mosquito", "ants"]),
    ("security", "Security", "high", ["security", "gate", "intruder", "theft"]),
    ("intercom", "Intercom / Internet", "low", ["intercom", "internet", "wifi", "cable"]),
    ("other", "Other", "medium", []),
]
#: Categories that are construction defects when raised during the Defect Liability Period.
DLP_CATEGORIES = {"civil", "waterproofing", "plumbing", "electrical", "carpentry", "painting"}
#: Safety words force urgent priority regardless of category.
SAFETY_KEYWORDS = ["fire", "smoke", "spark", "short circuit", "gas leak", "gas smell", "flood", "stuck in lift",
                   "trapped", "electrocut", "burning smell", "major leak", "collapse"]
DEFAULT_SLA = {"urgent": (30, 240, False), "high": (60, 480, True), "medium": (240, 1440, True),
               "low": (480, 4320, True)}

SR_OPEN = ("open", "acknowledged", "assigned", "scheduled", "in_progress", "on_hold", "reopened")
SR_DONE = ("resolved", "closed", "cancelled")
WO_ACTIVE = ("pending_approval", "open", "assigned", "in_progress", "paused")
WO_DONE = ("completed", "closed", "cancelled", "rejected")


# ===================================================================================================== categories & SLA


def ensure_defaults(db: Session) -> None:
    existing = set(db.execute(select(TicketCategory.code)).scalars())
    for code, name, prio, kws in DEFAULT_CATEGORIES:
        if code not in existing:
            db.add(TicketCategory(code=code, name=name, default_priority=prio, keywords=kws))
    db.flush()
    if not db.execute(select(SlaPolicy.id).where(SlaPolicy.project_id.is_(None), SlaPolicy.category_id.is_(None))
                      ).first():
        for prio, (resp, res, bh) in DEFAULT_SLA.items():
            db.add(SlaPolicy(priority=prio, response_minutes=resp, resolution_minutes=res, business_hours_only=bh))
        db.flush()


def category_by_code(db: Session, code: str) -> TicketCategory:
    cat = db.execute(select(TicketCategory).where(TicketCategory.code == code, TicketCategory.is_active.is_(True))
                     ).scalar_one_or_none()
    if cat is None:
        if any(c[0] == code for c in DEFAULT_CATEGORIES):
            ensure_defaults(db)
            return category_by_code(db, code)
        raise ValidationFailed(f"Unknown ticket category '{code}'")
    return cat


def suggest_category(db: Session, text: str) -> TicketCategory:
    """Deterministic keyword match (also used by the offline AI provider)."""
    ensure_defaults(db)
    lowered = f" {text.lower()} "
    best, best_score = None, 0
    for cat in db.execute(select(TicketCategory).where(TicketCategory.is_active.is_(True))).scalars():
        score = sum(len(k) for k in (cat.keywords or []) if k.lower() in lowered)
        if score > best_score:
            best, best_score = cat, score
    return best or category_by_code(db, "other")


def suggest_priority(category: TicketCategory, resident_urgency: str, text: str) -> str:
    lowered = text.lower()
    if any(k in lowered for k in SAFETY_KEYWORDS):
        return "urgent"
    idx = PRIORITIES.index(category.default_priority if category.default_priority in PRIORITIES else "medium")
    if resident_urgency == "urgent":
        idx = min(idx + 1, PRIORITIES.index("high"))
    elif resident_urgency == "low":
        idx = max(idx - 1, 0)
    return PRIORITIES[idx]


def create_category(db: Session, ctx: AccessContext, data: TicketCategoryIn) -> TicketCategory:
    if not ctx.is_company_wide or not ctx.has_permission_anywhere("manage_tickets"):
        raise Forbidden("Ticket categories are deployment-wide and managed by a company administrator")
    if db.execute(select(TicketCategory.id).where(TicketCategory.code == data.code)).first():
        raise Conflict("Category code exists")
    cat = TicketCategory(**data.model_dump())
    db.add(cat)
    db.flush()
    audit(db, ctx, "ticket_category.created", "ticket_category", cat.id, changes=data.model_dump(mode="json"))
    return cat


def create_sla_policy(db: Session, ctx: AccessContext, data: SlaPolicyIn) -> SlaPolicy:
    if data.project_id:
        ctx.require("manage_settings", project_id=data.project_id)
    elif not (ctx.is_company_wide and ctx.can("manage_settings")):
        raise Forbidden("Deployment-wide SLA policies need a company administrator")
    pol = db.execute(select(SlaPolicy).where(SlaPolicy.project_id == data.project_id if data.project_id else
                                             SlaPolicy.project_id.is_(None),
                                             SlaPolicy.category_id == data.category_id if data.category_id else
                                             SlaPolicy.category_id.is_(None),
                                             SlaPolicy.priority == data.priority)).scalar_one_or_none()
    if pol is None:
        pol = SlaPolicy(**data.model_dump())
        db.add(pol)
    else:
        for k, v in data.model_dump().items():
            setattr(pol, k, v)
    db.flush()
    audit(db, ctx, "sla_policy.saved", "sla_policy", pol.id, project_id=data.project_id,
          changes=data.model_dump(mode="json"))
    return pol


def sla_for(db: Session, project_id: uuid.UUID, category_id: uuid.UUID, priority: str) -> tuple[int, int, bool]:
    candidates = db.execute(select(SlaPolicy).where(
        SlaPolicy.priority == priority,
        or_(SlaPolicy.project_id == project_id, SlaPolicy.project_id.is_(None)),
        or_(SlaPolicy.category_id == category_id, SlaPolicy.category_id.is_(None)))).scalars().all()
    if candidates:
        best = max(candidates, key=lambda p: ((p.project_id is not None) * 2 + (p.category_id is not None)))
        return best.response_minutes, best.resolution_minutes, best.business_hours_only
    return DEFAULT_SLA.get(priority, DEFAULT_SLA["medium"])


def _due(db: Session, project_id: uuid.UUID, start: datetime, minutes: int, business_only: bool) -> datetime:
    if not business_only:
        return start + timedelta(minutes=minutes)
    s = project_settings(db, project_id).property
    return add_business_minutes(
        start, minutes, tz_name=project_timezone(db, project_id),
        business_start=time.fromisoformat(s.business_start), business_end=time.fromisoformat(s.business_end),
        workdays=set(s.workdays), holidays={date.fromisoformat(h) for h in s.holidays})


def _apply_sla(db: Session, sr: ServiceRequest, start: datetime | None = None) -> None:
    resp, res, bh = sla_for(db, sr.project_id, sr.category_id, sr.priority)
    start = start or sr.created_at or utcnow()
    sr.response_due_at = _due(db, sr.project_id, start, resp, bh)
    sr.resolution_due_at = _due(db, sr.project_id, start, res, bh)


# ===================================================================================================== visibility


def _restricted(g: Grant) -> bool:
    return "update_work_order" in g.permissions and not ({"manage_tickets", "assign_work_order"} & g.permissions)


def _full_ctx(ctx: AccessContext) -> AccessContext:
    return AccessContext(user=ctx.user, grants=[g for g in ctx.grants if not _restricted(g)],
                         request_id=ctx.request_id, actor_type=ctx.actor_type)


def _vendor_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return [v for v in db.execute(select(StaffProfile.vendor_id).where(
        StaffProfile.user_id == user_id, StaffProfile.vendor_id.is_not(None),
        StaffProfile.is_active.is_(True))).scalars()]


def _assigned_wo_clause(db: Session, ctx: AccessContext):
    restricted = [g for g in ctx.grants if _restricted(g)]
    if not restricted:
        return false()
    projects = {g.project_id for g in restricted if g.project_id}
    vendors = _vendor_ids(db, ctx.user_id)
    who = or_(WorkOrder.assignee_user_id == ctx.user_id, WorkOrder.vendor_id.in_(vendors) if vendors else false())
    if any(g.scope_type == "company" for g in restricted):
        return who
    return and_(who, WorkOrder.project_id.in_(projects))


def wo_clause(db: Session, ctx: AccessContext):
    return or_(_full_ctx(ctx).clause(WorkOrder, "view_tickets"), _assigned_wo_clause(db, ctx))


def sr_clause(db: Session, ctx: AccessContext):
    assigned_srs = select(WorkOrder.service_request_id).where(WorkOrder.service_request_id.is_not(None),
                                                              _assigned_wo_clause(db, ctx))
    return or_(_full_ctx(ctx).clause(ServiceRequest, "view_tickets"), ServiceRequest.raised_by == ctx.user_id,
               ServiceRequest.id.in_(assigned_srs))


def get_sr(db: Session, ctx: AccessContext, sr_id: uuid.UUID, *, lock: bool = False) -> ServiceRequest:
    stmt = select(ServiceRequest).where(ServiceRequest.id == sr_id, sr_clause(db, ctx))
    if lock:
        stmt = stmt.with_for_update(of=ServiceRequest)
    sr = db.execute(stmt).unique().scalar_one_or_none()
    if sr is None:
        raise NotFound()
    return sr


def get_wo(db: Session, ctx: AccessContext, wo_id: uuid.UUID, *, lock: bool = False) -> WorkOrder:
    stmt = select(WorkOrder).where(WorkOrder.id == wo_id, wo_clause(db, ctx))
    if lock:
        stmt = stmt.with_for_update()
    wo = db.execute(stmt).scalar_one_or_none()
    if wo is None:
        raise NotFound()
    return wo


def is_ticket_staff(ctx: AccessContext, obj: Any) -> bool:
    return ctx.can_on("manage_tickets", obj) or ctx.can_on("assign_work_order", obj)


def can_see_internal(ctx: AccessContext, obj: Any) -> bool:
    return is_ticket_staff(ctx, obj) or ctx.can_on("update_work_order", obj) or ctx.can_on("close_work_order", obj)


# ===================================================================================================== service requests


def _event(db: Session, sr: ServiceRequest, to: str, actor: uuid.UUID | None, note: str | None = None) -> None:
    db.add(ServiceRequestEvent(service_request_id=sr.id, project_id=sr.project_id, from_status=sr.status,
                               to_status=to, actor_id=actor, note=note))
    sr.status = to


def _tell_raiser(db: Session, sr: ServiceRequest, title: str, body: str) -> None:
    if sr.raised_by:
        notify(db, [sr.raised_by], title=title, body=body, category="ticket", project_id=sr.project_id,
               link=f"/tickets/{sr.id}")


def assignee_label(db: Session, wo: WorkOrder) -> str | None:
    """What a resident is told about who is coming: the in-house team, the vendor firm, or a named member of the
    in-house team (or a client-defined field role with a login) by first name only."""
    if wo.vendor_id:
        v = db.get(Vendor, wo.vendor_id)
        if v is None:
            return None
        return v.name.split()[0] if v.is_individual else v.name
    if wo.assignee_user_id:
        name = db.execute(select(User.full_name).where(User.id == wo.assignee_user_id)).scalar_one_or_none()
        return name.split()[0] if name else None
    return None


def _local(db: Session, project_id: uuid.UUID, at: datetime) -> str:
    return at.astimezone(tz(project_timezone(db, project_id))).strftime("%-d %b, %-I:%M %p")


def _sr_assigned(db: Session, sr: ServiceRequest, wo: WorkOrder) -> None:
    who = assignee_label(db, wo) or "The facility team"
    _tell_raiser(db, sr, f"Ticket {sr.number}: assigned", f"{who} will attend to \u201c{sr.title}\u201d.")


def _sr_scheduled(db: Session, actor: uuid.UUID | None, wo: WorkOrder) -> None:
    """A visit time on a request's work order moves the request to `scheduled` and tells the resident."""
    if not wo.service_request_id or not wo.scheduled_start or wo.status not in ("assigned", "paused"):
        return
    sr = db.get(ServiceRequest, wo.service_request_id)
    if sr is None or sr.status not in ("acknowledged", "assigned", "scheduled", "reopened"):
        return
    when = _local(db, sr.project_id, wo.scheduled_start)
    sr.scheduled_at = wo.scheduled_start
    _event(db, sr, "scheduled", actor, f"Visit on {when}")
    who = assignee_label(db, wo) or "The facility team"
    _tell_raiser(db, sr, f"Ticket {sr.number}: visit on {when}", f"{who} will visit for \u201c{sr.title}\u201d.")


def _staff_recipients(db: Session, sr: ServiceRequest, perm: str = "manage_tickets") -> list[uuid.UUID]:
    return users_with_permission(db, perm, project_id=sr.project_id, include_company=False)


def _in_dlp(db: Session, project_id: uuid.UUID, today: date) -> bool:
    p = db.get(Project, project_id)
    return bool(p and p.dlp_start and p.dlp_end and p.dlp_start <= today <= p.dlp_end)


def _ensure_defect(db: Session, sr: ServiceRequest, actor: uuid.UUID | None) -> None:
    if not sr.is_dlp_defect or db.execute(select(DefectRecord.id).where(DefectRecord.service_request_id == sr.id)
                                          ).first():
        return
    repeat = bool(sr.unit_id and db.execute(select(DefectRecord.id).where(
        DefectRecord.unit_id == sr.unit_id, DefectRecord.category_id == sr.category_id)).first())
    db.add(DefectRecord(project_id=sr.project_id, tower_id=sr.tower_id, unit_id=sr.unit_id,
                        service_request_id=sr.id, category_id=sr.category_id, is_repeat=repeat, created_by=actor))
    db.flush()


def create_service_request(db: Session, ctx: AccessContext, data: ServiceRequestIn) -> ServiceRequest:
    unit = None
    if data.unit_id:
        unit = db.get(Unit, data.unit_id)
        if unit is None:
            raise NotFound()
        ctx.require("create_ticket", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                    visible_perm="view_tickets")
        project_id, tower_id = unit.project_id, unit.tower_id
        if data.common_area_id:
            raise ValidationFailed("A ticket is either for a unit or for a common area")
    else:
        area = db.get(CommonArea, data.common_area_id)
        if area is None or area.project_id != data.project_id:
            raise NotFound()
        resident_ok = any(g.project_id == data.project_id and "create_ticket" in g.permissions and g.scope_type == "unit"
                          for g in ctx.grants)
        if not (resident_ok or ctx.can("create_ticket", project_id=data.project_id, tower_id=area.tower_id)):
            ctx.require("create_ticket", project_id=data.project_id)
        project_id, tower_id = area.project_id, area.tower_id
    category = category_by_code(db, data.category_code) if data.category_code else \
        suggest_category(db, f"{data.title} {data.description}")
    priority = suggest_priority(category, data.resident_urgency, f"{data.title} {data.description}")
    project = db.get(Project, project_id)
    today = local_today(project_timezone(db, project_id))
    sr = ServiceRequest(
        number=next_number(db, f"sr:{project.code}", f"SR-{project.code}"), project_id=project_id, tower_id=tower_id,
        unit_id=data.unit_id, common_area_id=data.common_area_id, raised_by=ctx.user_id, category_id=category.id,
        title=data.title, description=data.description, resident_urgency=data.resident_urgency, priority=priority,
        status="open", preferred_slot_start=data.preferred_slot_start, preferred_slot_end=data.preferred_slot_end,
        photo_attachment_ids=data.photo_attachment_ids, created_by=ctx.user_id,
        is_dlp_defect=bool(unit and category.code in DLP_CATEGORIES and _in_dlp(db, project_id, today)),
    )
    db.add(sr)
    db.flush()
    db.refresh(sr)
    _apply_sla(db, sr)
    db.add(ServiceRequestEvent(service_request_id=sr.id, project_id=project_id, to_status="open", actor_id=ctx.user_id))
    _ensure_defect(db, sr, ctx.user_id)
    notify(db, _staff_recipients(db, sr), title=f"New {priority} ticket {sr.number}", body=sr.title,
           category="ticket", project_id=project_id, link=f"/tickets/{sr.id}",
           priority="urgent" if priority == "urgent" else "normal", entity_type="service_request", entity_id=sr.id)
    audit(db, ctx, "service_request.created", "service_request", sr.id, project_id=project_id,
          changes={"category": category.code, "priority": priority, "unit_id": data.unit_id})
    return sr


def update_service_request(db: Session, ctx: AccessContext, sr_id: uuid.UUID, data: ServiceRequestUpdate
                           ) -> ServiceRequest:
    sr = get_sr(db, ctx, sr_id, lock=True)
    ctx.require_on("manage_tickets", sr)
    if sr.status in SR_DONE:
        raise InvalidTransition("The ticket is no longer open")
    changes: dict[str, Any] = {}
    if data.category_code:
        sr.category_id = category_by_code(db, data.category_code).id
        changes["category"] = data.category_code
    if data.priority and data.priority != sr.priority:
        changes["priority"] = {"from": sr.priority, "to": data.priority}
        sr.priority = data.priority
        sr.priority_source = "manual"
        _apply_sla(db, sr)  # clocks still run from creation
    if data.is_dlp_defect is not None:
        if data.is_dlp_defect and not ctx.can_on("manage_defects", sr):
            raise Forbidden()
        sr.is_dlp_defect = data.is_dlp_defect
        changes["is_dlp_defect"] = data.is_dlp_defect
        _ensure_defect(db, sr, ctx.user_id)
    audit(db, ctx, "service_request.updated", "service_request", sr.id, project_id=sr.project_id, changes=changes)
    return sr


def _active_wos(db: Session, sr_id: uuid.UUID) -> list[WorkOrder]:
    return list(db.execute(select(WorkOrder).where(WorkOrder.service_request_id == sr_id,
                                                   WorkOrder.status.in_(WO_ACTIVE))).scalars())


def transition(db: Session, ctx: AccessContext, sr_id: uuid.UUID, data: TransitionIn) -> ServiceRequest:
    sr = get_sr(db, ctx, sr_id, lock=True)
    staff = is_ticket_staff(ctx, sr)
    raiser = sr.raised_by == ctx.user_id or (sr.unit_id is not None and ctx.can_on("create_ticket", sr)
                                             and not staff)
    a = data.action
    now = utcnow()
    if a == "acknowledge":
        if not staff:
            raise Forbidden()
        if sr.status not in ("open", "reopened"):
            raise InvalidTransition(f"Cannot acknowledge a ticket that is {sr.status}")
        sr.responded_at = sr.responded_at or now
        _event(db, sr, "acknowledged", ctx.user_id, data.note)
    elif a == "schedule":
        if not staff:
            raise Forbidden()
        if not data.scheduled_at:
            raise ValidationFailed("scheduled_at is required")
        if sr.status not in ("acknowledged", "assigned", "scheduled", "reopened"):
            raise InvalidTransition(f"Cannot schedule a ticket that is {sr.status}")
        sr.scheduled_at = data.scheduled_at
        sr.responded_at = sr.responded_at or now
        _event(db, sr, "scheduled", ctx.user_id, data.note)
    elif a == "hold":
        if not staff:
            raise Forbidden()
        if sr.status not in ("acknowledged", "assigned", "scheduled", "in_progress", "reopened"):
            raise InvalidTransition(f"Cannot hold a ticket that is {sr.status}")
        if not data.note:
            raise ValidationFailed("A reason (note) is required to put a ticket on hold")
        sr.on_hold_reason = data.note
        _event(db, sr, "on_hold", ctx.user_id, data.note)
    elif a == "resume":
        if not staff:
            raise Forbidden()
        if sr.status != "on_hold":
            raise InvalidTransition("The ticket is not on hold")
        wos = _active_wos(db, sr.id)
        nxt = "in_progress" if any(w.status == "in_progress" for w in wos) else \
            "assigned" if any(w.status == "assigned" for w in wos) else "acknowledged"
        sr.on_hold_reason = None
        _event(db, sr, nxt, ctx.user_id, data.note)
    elif a == "resolve":
        if not staff:
            raise Forbidden()
        if sr.status not in ("acknowledged", "assigned", "scheduled", "in_progress", "reopened"):
            raise InvalidTransition(f"Cannot resolve a ticket that is {sr.status}")
        _resolve(db, sr, ctx.user_id, data.note or "Resolved by the facility team")
    elif a == "cancel":
        if not (staff or (raiser and sr.status in ("open", "acknowledged"))):
            raise Forbidden("Only open tickets can be cancelled by the resident")
        if sr.status not in ("open", "acknowledged", "assigned", "scheduled", "on_hold", "reopened"):
            raise InvalidTransition(f"Cannot cancel a ticket that is {sr.status}")
        sr.cancel_reason = data.note or "Cancelled"
        for wo in _active_wos(db, sr.id):
            _wo_event(db, wo, "cancelled", ctx.user_id, "Request cancelled")
        _event(db, sr, "cancelled", ctx.user_id, data.note)
    elif a == "reopen":
        if not (staff or raiser):
            raise Forbidden()
        recent = sr.closed_at is None or sr.closed_at > now - timedelta(days=7)
        if sr.status not in ("resolved", "closed") or not recent:
            raise InvalidTransition("Only resolved tickets (or closed within 7 days) can be reopened")
        sr.reopen_count += 1
        sr.resolved_at = None
        sr.closed_at = None
        sr.rating = None
        _event(db, sr, "reopened", ctx.user_id, data.note)
        notify(db, _staff_recipients(db, sr), title=f"Ticket {sr.number} reopened", body=data.note or sr.title,
               category="ticket", project_id=sr.project_id, link=f"/tickets/{sr.id}", priority="high")
    if sr.raised_by and sr.raised_by != ctx.user_id and a != "reopen":
        notify(db, [sr.raised_by], title=f"Ticket {sr.number}: {sr.status.replace('_', ' ')}",
               body=data.note or sr.title, category="ticket", project_id=sr.project_id, link=f"/tickets/{sr.id}")
    audit(db, ctx, f"service_request.{a}", "service_request", sr.id, project_id=sr.project_id,
          changes={"note": data.note})
    return sr


def _resolve(db: Session, sr: ServiceRequest, actor: uuid.UUID | None, note: str) -> None:
    sr.resolved_at = utcnow()
    sr.responded_at = sr.responded_at or sr.resolved_at
    _event(db, sr, "resolved", actor, note)
    if sr.raised_by:
        notify(db, [sr.raised_by], title=f"Ticket {sr.number} resolved",
               body="Please confirm the resolution and rate the service.", category="ticket",
               project_id=sr.project_id, link=f"/tickets/{sr.id}")


def confirm_resolution(db: Session, ctx: AccessContext, sr_id: uuid.UUID, data: ConfirmResolutionIn) -> ServiceRequest:
    sr = get_sr(db, ctx, sr_id, lock=True)
    if not (sr.raised_by == ctx.user_id or (sr.unit_id and ctx.can_on("create_ticket", sr)
                                            and not is_ticket_staff(ctx, sr))):
        raise Forbidden("Only the resident can confirm the resolution")
    if sr.status != "resolved":
        raise InvalidTransition("The ticket is not resolved")
    sr.rating = data.rating
    sr.rating_comment = data.comment
    sr.closed_at = utcnow()
    _event(db, sr, "closed", ctx.user_id, f"Confirmed by resident, rating {data.rating}")
    audit(db, ctx, "service_request.confirmed", "service_request", sr.id, project_id=sr.project_id,
          changes={"rating": data.rating})
    if data.rating <= 2:
        notify(db, _staff_recipients(db, sr, "close_work_order"), title=f"Low rating on {sr.number}",
               body=data.comment or f"Rated {data.rating}/5", category="ticket", project_id=sr.project_id,
               link=f"/tickets/{sr.id}", priority="high")
    return sr


def add_comment(db: Session, ctx: AccessContext, sr_id: uuid.UUID, data: CommentIn) -> ServiceRequestComment:
    sr = get_sr(db, ctx, sr_id)
    if data.is_internal and not can_see_internal(ctx, sr):
        raise Forbidden("Only staff can add internal notes")
    c = ServiceRequestComment(service_request_id=sr.id, project_id=sr.project_id, author_id=ctx.user_id,
                              body=data.body, is_internal=data.is_internal, attachment_ids=data.attachment_ids)
    db.add(c)
    db.flush()
    if not data.is_internal:
        targets = set(_staff_recipients(db, sr)) if sr.raised_by == ctx.user_id else {sr.raised_by} - {None}
        notify(db, [t for t in targets if t != ctx.user_id], title=f"New comment on {sr.number}",
               body=data.body[:200], category="ticket", project_id=sr.project_id, link=f"/tickets/{sr.id}")
    return c


def comments(db: Session, ctx: AccessContext, sr: ServiceRequest) -> list[dict[str, Any]]:
    from app.modules.property.schemas import CommentOut

    stmt = select(ServiceRequestComment, User.full_name).outerjoin(User, User.id == ServiceRequestComment.author_id) \
        .where(ServiceRequestComment.service_request_id == sr.id).order_by(ServiceRequestComment.created_at)
    if not can_see_internal(ctx, sr):
        stmt = stmt.where(ServiceRequestComment.is_internal.is_(False))
    out = []
    for c, name in db.execute(stmt):
        o = CommentOut.model_validate(c)
        o.author_name = name
        out.append(o.model_dump(mode="json"))
    return out


def sr_out(db: Session, sr: ServiceRequest) -> dict[str, Any]:
    from app.modules.property.schemas import ServiceRequestOut

    o = ServiceRequestOut.model_validate(sr)
    o.category_code, o.category_name = sr.category.code, sr.category.name
    if sr.unit_id:
        o.unit_number = db.execute(select(Unit.unit_number).where(Unit.id == sr.unit_id)).scalar_one_or_none()
    return o.model_dump(mode="json")


_STEPS = (("received", "Request received"), ("accepted", "Accepted"), ("assigned", "Assigned"),
          ("scheduled", "Visit scheduled"), ("started", "Work started"), ("fixed", "Fixed"),
          ("confirmed", "Confirmed"))
_STEP_OF = {"acknowledged": "accepted", "assigned": "assigned", "scheduled": "scheduled", "in_progress": "started",
            "resolved": "fixed", "closed": "confirmed"}
_HISTORY = {"open": "Request received", "acknowledged": "Accepted by the facility team", "assigned": "Assigned",
            "scheduled": "Visit scheduled", "in_progress": "Work started", "on_hold": "On hold",
            "resolved": "Marked fixed", "closed": "Closed", "reopened": "Reopened", "cancelled": "Cancelled"}
#: Notes shown to residents: what the facility team wrote on a step they took, never system or escalation notes.
_NOTE_SHOWN = ("scheduled", "on_hold", "resolved", "reopened", "cancelled")


def sr_progress(db: Session, sr: ServiceRequest) -> dict[str, Any]:
    """Where a request stands, in resident terms: the steps with their times, who is attending (vendor firm or the
    technician's first name), the visit time and a plain history. No costs, internal comments or contact details."""
    events = list(db.execute(select(ServiceRequestEvent).where(ServiceRequestEvent.service_request_id == sr.id)
                             .order_by(ServiceRequestEvent.created_at)).scalars())
    events = [e for e in events if e.from_status != e.to_status or e.to_status == "scheduled"]  # drop escalations
    since_reopen = events
    for i, e in enumerate(events):
        if e.to_status == "reopened":
            since_reopen = events[i + 1:]
    at: dict[str, datetime] = {"received": sr.created_at}
    for e in since_reopen:
        step = _STEP_OF.get(e.to_status)
        if step and step not in at:
            at[step] = e.created_at
    closed_by_team = sr.status == "closed" and sr.rating is None  # auto-closed, or closed by the team
    wos = list(db.execute(select(WorkOrder).where(WorkOrder.service_request_id == sr.id,
                                                  WorkOrder.status.not_in(("cancelled", "rejected")))
                          .order_by(WorkOrder.created_at.desc())).scalars())
    wo = wos[0] if wos else None
    if wo and wo.scheduled_start and "scheduled" not in at and wo.status in ("assigned", "paused"):
        at["scheduled"] = wo.created_at
    keys = [k for k, _ in _STEPS]
    reached = max((keys.index(k) for k in at), default=0)
    show = [(k, label) for k, label in _STEPS if k != "scheduled" or "scheduled" in at or reached < keys.index("started")]
    current = None if sr.status in ("cancelled", "closed") else next((k for k, _ in show if keys.index(k) > reached), None)
    steps = [{"key": k, "label": "Closed" if k == "confirmed" and closed_by_team else label, "at": at.get(k),
              "done": keys.index(k) <= reached, "current": k == current} for k, label in show]
    name = assignee_label(db, wo) if wo else None
    last_assigned = max((i for i, e in enumerate(events) if e.to_status == "assigned"), default=-1)
    history = []
    for i, e in enumerate(events):
        text = _HISTORY.get(e.to_status, e.to_status.replace("_", " ").capitalize())
        if e.to_status == "assigned" and i == last_assigned and name:
            text = f"Assigned to {name}"
        if e.to_status == "closed" and sr.rating is not None and e.actor_id == sr.raised_by:
            text = f"Confirmed fixed, rated {sr.rating} of 5"
        note = e.note if e.to_status in _NOTE_SHOWN else None
        history.append({"at": e.created_at, "text": text, "note": note})
    return {
        "state": sr.status,
        "steps": steps,
        "assignee": {"kind": "vendor" if wo.vendor_id and not _in_house(db, wo) else "team", "name": name, "visit_at": wo.scheduled_start,
                     "work_status": wo.status} if wo and name else None,
        "history": history,
    }


def sr_detail(db: Session, ctx: AccessContext, sr_id: uuid.UUID) -> dict[str, Any]:
    from app.modules.property.schemas import EventOut

    sr = get_sr(db, ctx, sr_id)
    out = sr_out(db, sr)
    out["comments"] = comments(db, ctx, sr)
    out["events"] = [EventOut.model_validate(e).model_dump(mode="json") for e in db.execute(
        select(ServiceRequestEvent).where(ServiceRequestEvent.service_request_id == sr.id)
        .order_by(ServiceRequestEvent.created_at)).scalars()]
    out["work_orders"] = [wo_out(db, w) for w in db.execute(
        select(WorkOrder).where(WorkOrder.service_request_id == sr.id, wo_clause(db, ctx))
        .order_by(WorkOrder.created_at)).scalars()]
    if not can_see_internal(ctx, sr):  # residents see progress, not costs or internal assignment details
        for w in out["work_orders"]:
            for k in ("estimated_cost", "actual_cost", "materials", "vendor_id", "approval_id", "approval_level"):
                w.pop(k, None)
    out["progress"] = jsonable(sr_progress(db, sr))
    out["can"] = {
        "manage": is_ticket_staff(ctx, sr), "confirm": sr.status == "resolved" and sr.raised_by == ctx.user_id,
        "reopen": sr.status in ("resolved", "closed"), "cancel": sr.status in ("open", "acknowledged"),
    }
    return out


def list_service_requests(db: Session, ctx: AccessContext, *, project_id=None, unit_id=None, status=None,
                          priority=None, category_code=None, breached: bool | None = None, mine: bool = False,
                          q: str | None = None):
    stmt = select(ServiceRequest).where(sr_clause(db, ctx))
    if project_id:
        stmt = stmt.where(ServiceRequest.project_id == project_id)
    if unit_id:
        stmt = stmt.where(ServiceRequest.unit_id == unit_id)
    if status == "active":
        stmt = stmt.where(ServiceRequest.status.in_(SR_OPEN))
    elif status:
        stmt = stmt.where(ServiceRequest.status == status)
    if priority:
        stmt = stmt.where(ServiceRequest.priority == priority)
    if category_code:
        stmt = stmt.join(TicketCategory, TicketCategory.id == ServiceRequest.category_id) \
            .where(TicketCategory.code == category_code)
    if breached:
        stmt = stmt.where(or_(ServiceRequest.response_breached.is_(True), ServiceRequest.resolution_breached.is_(True)))
    if mine:
        stmt = stmt.where(ServiceRequest.raised_by == ctx.user_id)
    if q:
        stmt = stmt.where(or_(ServiceRequest.title.ilike(f"%{q}%"), ServiceRequest.number.ilike(f"%{q}%")))
    return stmt.order_by(ServiceRequest.created_at.desc())


# ===================================================================================================== SLA jobs


def check_sla(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Flag breaches and escalate (level 1: facility managers, 2+: developer owner). Idempotent."""
    now = now or utcnow()
    counts = {"response_breached": 0, "resolution_breached": 0, "escalated": 0}
    rows = db.execute(select(ServiceRequest).where(ServiceRequest.status.in_(SR_OPEN))
                      .with_for_update(skip_locked=True)).unique().scalars().all()
    for sr in rows:
        if not sr.response_breached and sr.responded_at is None and sr.response_due_at and now > sr.response_due_at:
            sr.response_breached = True
            counts["response_breached"] += 1
        if not sr.resolution_breached and sr.resolution_due_at and now > sr.resolution_due_at:
            sr.resolution_breached = True
            counts["resolution_breached"] += 1
        if not sr.resolution_breached:
            continue
        steps = project_settings(db, sr.project_id).property.escalation_minutes
        overdue = (now - sr.resolution_due_at).total_seconds() / 60
        level = sum(1 for m in steps if overdue >= m)
        if level > sr.escalation_level:
            perm = "manage_tickets" if level == 1 else "approve_high_value_work"
            recipients = users_with_permission(db, perm, project_id=sr.project_id, include_company=level >= 2)
            notify(db, recipients, title=f"SLA breach L{level}: {sr.number}", body=sr.title, category="ticket",
                   project_id=sr.project_id, link=f"/tickets/{sr.id}", priority="high",
                   entity_type="service_request", entity_id=sr.id)
            db.add(ServiceRequestEvent(service_request_id=sr.id, project_id=sr.project_id, from_status=sr.status,
                                       to_status=sr.status, note=f"Escalated to level {level}"))
            sr.escalation_level = level
            counts["escalated"] += 1
    db.flush()
    return counts


def auto_close_resolved(db: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    n = 0
    for sr in db.execute(select(ServiceRequest).where(ServiceRequest.status == "resolved")
                         .with_for_update(skip_locked=True)).unique().scalars().all():
        days = project_settings(db, sr.project_id).property.auto_close_days
        if sr.resolved_at and sr.resolved_at <= now - timedelta(days=days):
            sr.closed_at = now
            _event(db, sr, "closed", None, f"Auto-closed after {days} days without resident response")
            n += 1
    db.flush()
    return n


# ===================================================================================================== work orders


def _wo_event(db: Session, wo: WorkOrder, to: str, actor: uuid.UUID | None, note: str | None = None) -> None:
    db.add(WorkOrderEvent(work_order_id=wo.id, project_id=wo.project_id, from_status=wo.status, to_status=to,
                          actor_id=actor, note=note))
    wo.status = to


def _approval_level(db: Session, project_id: uuid.UUID, cost: Decimal) -> str | None:
    s = project_settings(db, project_id).property
    if cost > s.owner_approval_threshold:
        return "owner"
    if cost > s.manager_approval_threshold:
        return "manager"
    return None


def _check_assignee(db: Session, project_id: uuid.UUID, user_id: uuid.UUID | None, vendor_id: uuid.UUID | None
                    ) -> None:
    if user_id:
        user = db.get(User, user_id)
        if user is None or not user.is_active:
            raise ValidationFailed("Unknown assignee")
        if not build_access_context(db, user).can("update_work_order", project_id=project_id):
            raise ValidationFailed("The assignee cannot work orders in this project")
    if vendor_id:
        v = db.get(Vendor, vendor_id)
        if v is None or not v.is_active:
            raise ValidationFailed("Unknown or inactive vendor")


def _request_wo_approval(db: Session, ctx: AccessContext, wo: WorkOrder) -> None:
    level = _approval_level(db, wo.project_id, wo.estimated_cost)
    wo.approval_level = level
    if level is None or (level == "manager" and ctx.can("approve_work_order", project_id=wo.project_id)):
        return  # within limits, or the creating manager's own approval authority covers it
    perm = "approve_high_value_work" if level == "owner" else "approve_work_order"
    a = request_approval(db, ctx, action_type="work_order.approve",
                         title=f"Work order {wo.number}: {wo.title} ({wo.estimated_cost})",
                         params={"work_order_id": str(wo.id), "estimated_cost": str(wo.estimated_cost),
                                 "level": level},
                         required_permission=perm, project_id=wo.project_id, unit_id=wo.unit_id,
                         entity_type="work_order", entity_id=wo.id, amount=wo.estimated_cost,
                         expires_in_hours=24 * 7)
    wo.approval_id = a.id
    _wo_event(db, wo, "pending_approval", ctx.user_id, f"Awaiting {level} approval")


def create_work_order(db: Session, ctx: AccessContext, data: WorkOrderIn, *, source: str = "manual") -> WorkOrder:
    sr = None
    if data.service_request_id:
        sr = get_sr(db, ctx, data.service_request_id, lock=True)
        if sr.status in SR_DONE:
            raise InvalidTransition("The request is closed")
        project_id, tower_id, unit_id = sr.project_id, sr.tower_id, sr.unit_id
        source = "request"
    else:
        project_id = data.project_id
        unit = db.get(Unit, data.unit_id) if data.unit_id else None
        if data.unit_id and (unit is None or unit.project_id != project_id):
            raise NotFound()
        tower_id, unit_id = (unit.tower_id if unit else None), data.unit_id
    ctx.require("assign_work_order", project_id=project_id, tower_id=tower_id, unit_id=unit_id,
                visible_perm="view_tickets")
    asset = None
    if data.asset_id:
        asset = db.get(Asset, data.asset_id)
        if asset is None or asset.project_id != project_id:
            raise ValidationFailed("Unknown asset")
        tower_id = tower_id or asset.tower_id
    _check_assignee(db, project_id, data.assignee_user_id, data.vendor_id)
    project = db.get(Project, project_id)
    wo = WorkOrder(number=next_number(db, f"wo:{project.code}", f"WO-{project.code}"), project_id=project_id,
                   tower_id=tower_id, unit_id=unit_id, service_request_id=sr.id if sr else None,
                   asset_id=data.asset_id, source=source, title=data.title, scope=data.scope,
                   checklist=[{"item": i, "done": False} for i in data.checklist],
                   priority=data.priority or (sr.priority if sr else "medium"), estimated_cost=data.estimated_cost,
                   scheduled_start=data.scheduled_start, status="open", created_by=ctx.user_id)
    db.add(wo)
    db.flush()
    db.add(WorkOrderEvent(work_order_id=wo.id, project_id=project_id, to_status="open", actor_id=ctx.user_id))
    _request_wo_approval(db, ctx, wo)
    if data.assignee_user_id or data.vendor_id:
        _assign(db, ctx, wo, data.assignee_user_id, data.vendor_id, data.scheduled_start)
    if sr is not None:
        sr.responded_at = sr.responded_at or utcnow()
        if sr.status in ("open", "acknowledged", "reopened") and wo.status == "assigned":
            _event(db, sr, "assigned", ctx.user_id, f"Work order {wo.number}")
            _sr_assigned(db, sr, wo)
            _sr_scheduled(db, ctx.user_id, wo)
        elif sr.status == "open":
            _event(db, sr, "acknowledged", ctx.user_id, f"Work order {wo.number} created")
    audit(db, ctx, "work_order.created", "work_order", wo.id, project_id=project_id,
          changes={"source": source, "estimated_cost": data.estimated_cost, "approval_level": wo.approval_level})
    return wo


def _assign(db: Session, ctx: AccessContext | None, wo: WorkOrder, user_id, vendor_id, scheduled_start) -> None:
    wo.assignee_user_id = user_id
    wo.vendor_id = vendor_id
    if scheduled_start:
        wo.scheduled_start = scheduled_start
    if wo.status in ("open", "assigned"):
        _wo_event(db, wo, "assigned", getattr(ctx, "user_id", None),
                  f"Assigned to {'user' if user_id else 'vendor'}")
    targets = [user_id] if user_id else []
    if vendor_id:
        targets += [s for s in db.execute(select(StaffProfile.user_id).where(
            StaffProfile.vendor_id == vendor_id, StaffProfile.is_active.is_(True))).scalars()]
    notify(db, targets, title=f"New job {wo.number}", body=wo.title, category="work_order", project_id=wo.project_id,
           link=f"/jobs/{wo.id}", priority="high" if wo.priority in ("high", "urgent") else "normal",
           entity_type="work_order", entity_id=wo.id)


def assign_work_order(db: Session, ctx: AccessContext, wo_id: uuid.UUID, data: AssignIn) -> WorkOrder:
    wo = get_wo(db, ctx, wo_id, lock=True)
    ctx.require_on("assign_work_order", wo)
    if wo.status not in ("open", "assigned", "paused", "pending_approval"):
        raise InvalidTransition(f"Cannot reassign a work order that is {wo.status}")
    _check_assignee(db, wo.project_id, data.assignee_user_id, data.vendor_id)
    _assign(db, ctx, wo, data.assignee_user_id, data.vendor_id, data.scheduled_start)
    if wo.service_request_id and wo.status == "assigned":
        sr = db.get(ServiceRequest, wo.service_request_id)
        if sr.status in ("open", "acknowledged", "reopened", "assigned", "scheduled"):
            sr.responded_at = sr.responded_at or utcnow()
            if sr.status != "assigned":
                _event(db, sr, "assigned", ctx.user_id, f"Work order {wo.number} assigned")
            _sr_assigned(db, sr, wo)
            if data.scheduled_start:
                _sr_scheduled(db, ctx.user_id, wo)
    audit(db, ctx, "work_order.assigned", "work_order", wo.id, project_id=wo.project_id,
          changes={"assignee_user_id": data.assignee_user_id, "vendor_id": data.vendor_id})
    return wo


def update_work_order(db: Session, ctx: AccessContext, wo_id: uuid.UUID, data: WorkOrderUpdate) -> WorkOrder:
    wo = get_wo(db, ctx, wo_id, lock=True)
    ctx.require_on("assign_work_order", wo)
    if wo.status in WO_DONE:
        raise InvalidTransition("The work order is finished")
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        if k != "estimated_cost":
            setattr(wo, k, v)
    if "estimated_cost" in changes and Decimal(changes["estimated_cost"]) != wo.estimated_cost:
        if wo.status == "in_progress":
            raise InvalidTransition("Pause the work order before changing its estimate")
        old_level = wo.approval_level
        wo.estimated_cost = Decimal(changes["estimated_cost"])
        new_level = _approval_level(db, wo.project_id, wo.estimated_cost)
        if new_level is not None and (old_level is None or (old_level == "manager" and new_level == "owner")
                                      or wo.status == "pending_approval"):
            prev = wo.status
            if wo.approval_id:
                old = db.get(ActionApproval, wo.approval_id)
                if old and old.status == "pending":
                    old.status = "superseded"
            _request_wo_approval(db, ctx, wo)
            if wo.status != "pending_approval":
                wo.status = prev
    if changes.get("scheduled_start"):
        _sr_scheduled(db, ctx.user_id, wo)
    audit(db, ctx, "work_order.updated", "work_order", wo.id, project_id=wo.project_id,
          changes={k: str(v) for k, v in changes.items()})
    return wo


def _approve_wo(db: Session, ctx: AccessContext, a: ActionApproval) -> dict[str, Any]:
    wo = db.execute(select(WorkOrder).where(WorkOrder.id == uuid.UUID(a.params["work_order_id"])).with_for_update()
                    ).scalar_one()
    if wo.status != "pending_approval" or wo.approval_id != a.id:
        raise InvalidTransition("The work order changed since approval was requested")
    if Decimal(a.params["estimated_cost"]) != wo.estimated_cost:
        raise InvalidTransition("The estimate changed since approval was requested")
    _wo_event(db, wo, "assigned" if (wo.assignee_user_id or wo.vendor_id) else "open", ctx.user_id,
              f"Approved ({a.params['level']})")
    if wo.status == "assigned":
        _assign(db, ctx, wo, wo.assignee_user_id, wo.vendor_id, None)
    return {"work_order_id": str(wo.id), "status": wo.status}


def _reject_wo(db: Session, ctx: AccessContext, a: ActionApproval) -> None:
    wo = db.get(WorkOrder, uuid.UUID(a.params["work_order_id"]))
    if wo and wo.status == "pending_approval":
        _wo_event(db, wo, "rejected", ctx.user_id, a.decision_note)


register_handler(ApprovalHandler("work_order.approve", execute=_approve_wo, on_reject=_reject_wo))


def _can_work(db: Session, ctx: AccessContext, wo: WorkOrder) -> bool:
    if ctx.can_on("close_work_order", wo):
        return True
    if not ctx.can("update_work_order", project_id=wo.project_id, tower_id=wo.tower_id, unit_id=wo.unit_id):
        return False
    return wo.assignee_user_id == ctx.user_id or (wo.vendor_id is not None and wo.vendor_id in _vendor_ids(db, ctx.user_id))


def _in_house(db: Session, wo: WorkOrder) -> bool:
    if not wo.vendor_id:
        return False
    return bool(db.execute(select(Vendor.is_in_house).where(Vendor.id == wo.vendor_id)).scalar_one_or_none())


def _records_for_vendor(ctx: AccessContext, wo: WorkOrder) -> bool:
    """Field staff and vendors have no login in this edition: the manager records the visit, start and completion of
    jobs given to the in-house team or a vendor firm. The visit code (which proves a logged-in field worker is at the
    door) and the after photo do not apply; the resident still confirms the fix."""
    return wo.vendor_id is not None and wo.assignee_user_id is None and ctx.can_on("close_work_order", wo)


def _for_vendor_note(db: Session, wo: WorkOrder) -> str:
    if _in_house(db, wo):
        return "Recorded by the facility team"
    return f"Recorded by the facility team for {assignee_label(db, wo) or 'the vendor'}"


def _otp_hash(wo: WorkOrder, code: str) -> str:
    return sha256_hex(f"{wo.id}:{code}")


def send_visit_otp(db: Session, ctx: AccessContext, wo_id: uuid.UUID) -> dict[str, Any]:
    """Technician at the door: the resident receives a one-time code to read out, confirming the visit."""
    wo = get_wo(db, ctx, wo_id, lock=True)
    if not _can_work(db, ctx, wo):
        raise Forbidden()
    if not wo.unit_id:
        raise ValidationFailed("Visit codes apply to unit visits only")
    if wo.status not in ("assigned", "paused"):
        raise InvalidTransition(f"Work order is {wo.status}")
    hit("visit-otp", str(wo.id), limit=5, window_seconds=3600)
    code = random_numeric_code(4)
    wo.visit_otp_hash = _otp_hash(wo, code)
    notify(db, unit_residents(db, wo.unit_id, "view_tickets"), title=f"Visit code for {wo.number}: {code}",
           body=f"Share this code with the maintenance person only when they are at your door ({wo.title}).",
           category="work_order", project_id=wo.project_id, priority="urgent", entity_type="work_order",
           entity_id=wo.id)
    return {"sent": True, "expires_in_minutes": 60}


def start_work_order(db: Session, ctx: AccessContext, wo_id: uuid.UUID, data: StartIn) -> WorkOrder:
    wo = get_wo(db, ctx, wo_id, lock=True)
    if not _can_work(db, ctx, wo):
        raise Forbidden()
    if wo.status not in ("assigned", "paused"):
        raise InvalidTransition(f"Cannot start a work order that is {wo.status}")
    on_behalf = _records_for_vendor(ctx, wo)
    if wo.unit_id and wo.source == "request" and wo.visit_confirmed_at is None and not on_behalf:
        hit("visit-otp-verify", str(wo.id), limit=10, window_seconds=3600)
        if not wo.visit_otp_hash:
            raise ValidationFailed("Send a visit code to the resident first")
        if not data.visit_otp or not constant_time_equals(_otp_hash(wo, data.visit_otp), wo.visit_otp_hash):
            raise ValidationFailed("Incorrect visit code")
        wo.visit_confirmed_at = utcnow()
        wo.visit_otp_hash = None
    now = utcnow()
    wo.started_at = wo.started_at or now
    wo.last_started_at = now
    if data.before_photo_ids:
        wo.before_photo_ids = list(wo.before_photo_ids or []) + data.before_photo_ids
    _wo_event(db, wo, "in_progress", ctx.user_id, _for_vendor_note(db, wo) if on_behalf else None)
    if wo.service_request_id:
        sr = db.get(ServiceRequest, wo.service_request_id)
        if sr.status in ("acknowledged", "assigned", "scheduled", "reopened"):
            _event(db, sr, "in_progress", ctx.user_id, f"Work started on {wo.number}")
            who = assignee_label(db, wo) or "The facility team"
            _tell_raiser(db, sr, f"Ticket {sr.number}: work started", f"{who} has started on \u201c{sr.title}\u201d.")
    audit(db, ctx, "work_order.started", "work_order", wo.id, project_id=wo.project_id)
    return wo


def _accumulate(wo: WorkOrder) -> None:
    if wo.last_started_at:
        wo.time_spent_minutes += int((utcnow() - wo.last_started_at).total_seconds() // 60)
        wo.last_started_at = None


def pause_work_order(db: Session, ctx: AccessContext, wo_id: uuid.UUID, note: str | None) -> WorkOrder:
    wo = get_wo(db, ctx, wo_id, lock=True)
    if not _can_work(db, ctx, wo):
        raise Forbidden()
    if wo.status != "in_progress":
        raise InvalidTransition("Only work in progress can be paused")
    _accumulate(wo)
    _wo_event(db, wo, "paused", ctx.user_id, note)
    return wo


def complete_work_order(db: Session, ctx: AccessContext, wo_id: uuid.UUID, data: CompleteIn) -> WorkOrder:
    wo = get_wo(db, ctx, wo_id, lock=True)
    if not _can_work(db, ctx, wo):
        raise Forbidden()
    if wo.status not in ("in_progress", "paused"):
        raise InvalidTransition(f"Cannot complete a work order that is {wo.status}")
    on_behalf = _records_for_vendor(ctx, wo)
    if wo.source == "request" and wo.unit_id and not data.after_photo_ids and not on_behalf:
        raise ValidationFailed("An after photo is required for in-unit repairs")
    _accumulate(wo)
    wo.completed_at = utcnow()
    wo.completion_notes = data.completion_notes
    wo.actual_cost = data.actual_cost
    wo.materials = data.materials
    wo.after_photo_ids = list(wo.after_photo_ids or []) + data.after_photo_ids
    wo.signature_attachment_id = data.signature_attachment_id
    if data.checklist_results:
        done = {str(r.get("item")): bool(r.get("done")) for r in data.checklist_results}
        wo.checklist = [{**c, "done": done.get(c["item"], c.get("done", False))} for c in wo.checklist or []]
    _wo_event(db, wo, "completed", ctx.user_id,
              f"{_for_vendor_note(db, wo)}: {data.completion_notes}"[:200] if on_behalf else data.completion_notes[:200])
    if wo.asset_id:
        from app.modules.property.assets_service import end_open_downtime

        end_open_downtime(db, wo.asset_id, wo.id)
    if wo.service_request_id:
        sr = db.execute(select(ServiceRequest).where(ServiceRequest.id == wo.service_request_id).with_for_update(
            of=ServiceRequest)).unique().scalar_one()
        if sr.status not in SR_DONE and not _active_wos(db, sr.id):
            _resolve(db, sr, ctx.user_id, f"Work order {wo.number} completed")
    notify(db, users_with_permission(db, "close_work_order", project_id=wo.project_id, include_company=False),
           title=f"{wo.number} completed — verify and close", body=wo.title, category="work_order",
           project_id=wo.project_id, link=f"/work-orders/{wo.id}")
    audit(db, ctx, "work_order.completed", "work_order", wo.id, project_id=wo.project_id,
          changes={"actual_cost": data.actual_cost, "minutes": wo.time_spent_minutes})
    return wo


def close_work_order(db: Session, ctx: AccessContext, wo_id: uuid.UUID, note: str | None) -> WorkOrder:
    wo = get_wo(db, ctx, wo_id, lock=True)
    ctx.require_on("close_work_order", wo)
    if wo.status != "completed":
        raise InvalidTransition("Only completed work orders can be closed")
    wo.closed_at = utcnow()
    _wo_event(db, wo, "closed", ctx.user_id, note or "Verified")
    audit(db, ctx, "work_order.closed", "work_order", wo.id, project_id=wo.project_id)
    return wo


def cancel_work_order(db: Session, ctx: AccessContext, wo_id: uuid.UUID, note: str | None) -> WorkOrder:
    wo = get_wo(db, ctx, wo_id, lock=True)
    ctx.require_on("assign_work_order", wo)
    if wo.status in WO_DONE:
        raise InvalidTransition(f"Work order is {wo.status}")
    if wo.approval_id:
        a = db.get(ActionApproval, wo.approval_id)
        if a and a.status == "pending":
            a.status = "cancelled"
    _accumulate(wo)
    _wo_event(db, wo, "cancelled", ctx.user_id, note)
    audit(db, ctx, "work_order.cancelled", "work_order", wo.id, project_id=wo.project_id, changes={"note": note})
    return wo


def wo_out(db: Session, wo: WorkOrder) -> dict[str, Any]:
    from app.modules.property.schemas import WorkOrderOut

    o = WorkOrderOut.model_validate(wo)
    if wo.unit_id:
        o.unit_number = db.execute(select(Unit.unit_number).where(Unit.id == wo.unit_id)).scalar_one_or_none()
    if wo.service_request_id:
        o.service_request_number = db.execute(select(ServiceRequest.number).where(
            ServiceRequest.id == wo.service_request_id)).scalar_one_or_none()
    if wo.asset_id:
        o.asset_name = db.execute(select(Asset.name).where(Asset.id == wo.asset_id)).scalar_one_or_none()
    if wo.assignee_user_id:
        o.assignee_name = db.execute(select(User.full_name).where(User.id == wo.assignee_user_id)).scalar_one_or_none()
    if wo.vendor_id:
        v = db.execute(select(Vendor.name, Vendor.is_in_house, Vendor.is_individual)
                       .where(Vendor.id == wo.vendor_id)).one_or_none()
        if v:
            o.vendor_name, o.vendor_in_house, o.vendor_individual = v.name, v.is_in_house, v.is_individual
    return o.model_dump(mode="json")


def partner_kind(v: Vendor) -> str:
    return "in-house staff" if v.is_individual else "in-house team" if v.is_in_house else "vendor"


def partner_workload(db: Session, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """Who jobs can go to: the in-house team, its named members (added by the manager, no login), then active vendor
    firms, with open job counts in the project."""
    from app.modules.platform_core.service import ensure_in_house_team

    ensure_in_house_team(db)  # installs set up before the team existed get it here
    open_jobs = (select(WorkOrder.vendor_id, func.count().label("n")).where(
        WorkOrder.project_id == project_id, WorkOrder.status.in_(WO_ACTIVE), WorkOrder.vendor_id.is_not(None))
        .group_by(WorkOrder.vendor_id).subquery())
    rows = db.execute(select(Vendor, func.coalesce(open_jobs.c.n, 0)).outerjoin(
        open_jobs, open_jobs.c.vendor_id == Vendor.id).where(Vendor.is_active.is_(True))
        .order_by(Vendor.is_in_house.desc(), Vendor.is_individual, Vendor.name)).all()
    return [{"vendor_id": v.id, "name": v.name, "kind": partner_kind(v), "phone": v.phone, "services": v.services,
             "open_jobs": n} for v, n in rows]


def list_work_orders(db: Session, ctx: AccessContext, *, project_id=None, status=None, assignee_id=None,
                     asset_id=None, source=None, mine: bool = False):
    stmt = select(WorkOrder).where(wo_clause(db, ctx))
    if project_id:
        stmt = stmt.where(WorkOrder.project_id == project_id)
    if status == "active":
        stmt = stmt.where(WorkOrder.status.in_(WO_ACTIVE))
    elif status:
        stmt = stmt.where(WorkOrder.status == status)
    if assignee_id:
        stmt = stmt.where(WorkOrder.assignee_user_id == assignee_id)
    if asset_id:
        stmt = stmt.where(WorkOrder.asset_id == asset_id)
    if source:
        stmt = stmt.where(WorkOrder.source == source)
    if mine:
        vendors = _vendor_ids(db, ctx.user_id)
        stmt = stmt.where(or_(WorkOrder.assignee_user_id == ctx.user_id,
                              WorkOrder.vendor_id.in_(vendors) if vendors else false()))
    return stmt.order_by(WorkOrder.created_at.desc())


def technician_jobs(db: Session, ctx: AccessContext) -> list[dict[str, Any]]:
    order = {"urgent": 0, "high": 1, "medium": 2, "low": 3}
    rows = db.execute(list_work_orders(db, ctx, mine=True).where(
        WorkOrder.status.in_(("assigned", "in_progress", "paused")))).scalars().all()
    rows.sort(key=lambda w: (order.get(w.priority, 9), w.scheduled_start or w.created_at))
    return [wo_out(db, w) for w in rows]


def suggest_technicians(db: Session, project_id: uuid.UUID, category_code: str | None, limit: int = 5
                        ) -> list[dict[str, Any]]:
    """Technicians in the project, skill matches first, then by current open workload."""
    load = select(WorkOrder.assignee_user_id, func.count().label("n")).where(
        WorkOrder.status.in_(("assigned", "in_progress", "paused"))).group_by(WorkOrder.assignee_user_id).subquery()
    rows = db.execute(select(User, StaffProfile.skills, func.coalesce(load.c.n, 0))
                      .join(StaffProfile, StaffProfile.user_id == User.id)
                      .outerjoin(load, load.c.assignee_user_id == User.id)
                      .where(StaffProfile.project_id == project_id, StaffProfile.staff_type == "technician",
                             StaffProfile.is_active.is_(True), User.is_active.is_(True))).all()
    scored = sorted(rows, key=lambda r: (category_code not in (r[1] or []), r[2], r[0].full_name))
    return [{"user_id": u.id, "name": u.full_name, "skills": skills or [], "open_jobs": n,
             "skill_match": bool(category_code and category_code in (skills or []))}
            for u, skills, n in scored[:limit]]
