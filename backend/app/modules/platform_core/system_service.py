"""Support services for platform-core routes: profile payloads, masking, attachments, notifications, approvals and
privacy requests."""

from __future__ import annotations

import mimetypes
import uuid
from typing import Any

from fastapi.responses import Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.audit import audit, diff
from app.core.config import get_settings
from app.core.errors import NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.security import sha256_hex
from app.core.utils import PageParams, mask_email, mask_phone, paginate, utcnow
from app.integrations.storage import LocalStorage, get_scanner, get_storage
from app.modules.notifications.models import Notification, NotificationPreference
from app.modules.platform_core import approvals as approval_engine
from app.modules.platform_core import occupancy_service as occ
from app.modules.platform_core.models import (
    ActionApproval,
    Attachment,
    ConsentRecord,
    DataRequest,
    Household,
    HouseholdMember,
    MoveEvent,
    Project,
    Tenancy,
    Tower,
    Unit,
    UnitOwnership,
    User,
)
from app.modules.platform_core.schemas import (
    ApprovalDecisionIn,
    ApprovalOut,
    ConsentIn,
    DataRequestIn,
    MoveEventOut,
    NotificationPrefsIn,
    OwnershipOut,
    TenancyOut,
    UnitOut,
    UserUpdate,
)

ALLOWED_TYPES = {
    "image/jpeg", "image/png", "image/webp", "image/heic", "application/pdf", "video/mp4", "text/csv",
}
#: Attachment purposes that may only be served through their owning module (never the generic endpoint).
RESTRICTED_PURPOSES = {"household_document", "staff_id_document"}
PURPOSE_PERMISSION = {
    "ticket_photo": "view_tickets", "work_order_photo": "view_tickets", "signature": "view_tickets",
    "inspection_photo": "view_tickets", "delivery_proof": "order_service", "concierge_confirmation":
    "view_household_private", "payment_proof": "view_dues", "staff_photo": "manage_gate", "notice_attachment":
    "view_community", "logo": None, "general": None,
}


# ------------------------------------------------------------------ profile


def me_payload(db: Session, ctx: AccessContext) -> dict[str, Any]:
    u = ctx.user
    unit_ids = ctx.unit_ids
    units = []
    if unit_ids:
        rows = db.execute(select(Unit, Project, Tower).join(Project, Project.id == Unit.project_id)
                          .outerjoin(Tower, Tower.id == Unit.tower_id).where(Unit.id.in_(unit_ids))).all()
        rel = {g.scope_id: g.role_key for g in ctx.grants if g.scope_type == "unit"}
        for unit, project, tower in sorted(rows, key=lambda r: r[0].unit_number):
            units.append({"unit_id": unit.id, "unit_number": unit.unit_number, "project_id": project.id,
                          "project_name": project.name, "tower_name": tower.name if tower else None,
                          "relationship": rel.get(unit.id, "resident")})
    pids = ctx.project_ids_for("view_projects")
    stmt = select(Project).order_by(Project.name)
    if pids is not None:
        stmt = stmt.where(Project.id.in_(pids | ctx.member_project_ids or {uuid.uuid4()}))
    projects = [{"id": p.id, "name": p.name, "code": p.code} for p in db.execute(stmt).scalars()]
    return {
        "id": u.id, "full_name": u.full_name, "email": u.email, "phone": u.phone, "shells": ctx.shells,
        "permissions": sorted(ctx.permissions),
        "grants": [{"assignment_id": g.assignment_id, "role_key": g.role_key, "role_name": g.role_name,
                    "shell": g.shell, "scope_type": g.scope_type, "scope_id": g.scope_id, "project_id": g.project_id}
                   for g in ctx.grants],
        "units": units, "projects": projects,
    }


def can_see_contact(ctx: AccessContext, project_id: uuid.UUID | None, unit_id: uuid.UUID | None = None) -> bool:
    return ctx.can("view_contact_details", project_id=project_id, unit_id=unit_id) or ctx.can(
        "view_contact_details", project_id=project_id)


def user_out(u: User, grants: list, ctx: AccessContext, unmask: bool = False) -> dict[str, Any]:
    project_ids = {g.project_id for g in grants}
    show = unmask or u.id == ctx.user_id or ctx.can("view_contact_details") or any(
        can_see_contact(ctx, p) for p in project_ids if p)
    return {
        "id": u.id, "full_name": u.full_name,
        "email": u.email if show else mask_email(u.email), "phone": u.phone if show else mask_phone(u.phone),
        "is_active": u.is_active, "last_login_at": u.last_login_at,
        "roles": [{"assignment_id": a.id, "role_key": a.role.key, "role_name": a.role.name, "shell": a.role.shell,
                   "scope_type": a.scope_type, "scope_id": a.scope_id, "project_id": a.project_id} for a in grants],
    }


def update_user(db: Session, ctx: AccessContext, user: User, data: UserUpdate) -> dict[str, Any]:
    if data.is_active is False and user.id == ctx.user_id:
        raise ValidationFailed("You cannot deactivate your own account")
    changes = diff(user, data.model_dump(exclude_unset=True))
    audit(db, ctx, "user.updated", "user", user.id, changes=changes)
    from app.modules.platform_core.service import grants_for_users

    return user_out(user, grants_for_users(db, [user.id])[user.id], ctx)


def login_status(u: User | None) -> str:
    """none (no login), active (password set), invited (link still valid) or invite_expired."""
    if u is None:
        return "none"
    if u.password_hash:
        return "active"
    return "invited" if u.invite_expires_at and u.invite_expires_at > utcnow() else "invite_expired"


def member_out(m: HouseholdMember, ctx: AccessContext, unmask: bool = False) -> dict[str, Any]:
    show = unmask or m.user_id == ctx.user_id or ctx.can(
        "view_household_private", project_id=m.project_id, unit_id=m.unit_id) or can_see_contact(
        ctx, m.project_id, m.unit_id)
    return {"id": m.id, "household_id": m.household_id, "user_id": m.user_id, "full_name": m.full_name,
            "relation": m.relation, "phone": m.phone if show else mask_phone(m.phone),
            "email": m.email if show else mask_email(m.email), "member_type": m.member_type,
            "delegated_permissions": m.delegated_permissions, "is_active": m.is_active, "from_date": m.from_date,
            "to_date": m.to_date, "login": login_status(m.user) if m.user_id else "none"}


def household_payload(db: Session, ctx: AccessContext, hh: Household) -> dict[str, Any]:
    members = db.execute(select(HouseholdMember).where(HouseholdMember.household_id == hh.id)
                         .order_by(HouseholdMember.is_active.desc(), HouseholdMember.created_at)).scalars()
    return {"id": hh.id, "unit_id": hh.unit_id, "project_id": hh.project_id, "name": hh.name,
            "primary_user_id": hh.primary_user_id, "active_from": hh.active_from, "active_to": hh.active_to,
            "emergency_contacts": hh.emergency_contacts or [],
            "members": [member_out(m, ctx) for m in members]}


def occupancy_payload(db: Session, ctx: AccessContext, unit_id: uuid.UUID) -> dict[str, Any]:
    unit = db.get(Unit, unit_id)
    if unit is None or not (
        ctx.can("view_residents", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id)
        or ctx.can("view_household", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id)
    ):
        raise NotFound()
    owners = db.execute(select(UnitOwnership).where(UnitOwnership.unit_id == unit.id)
                        .order_by(UnitOwnership.from_date.desc())).scalars().all()
    tenancies = db.execute(select(Tenancy).where(Tenancy.unit_id == unit.id).order_by(Tenancy.created_at.desc())).scalars().all()
    hh = occ.active_household(db, unit.id)
    events = db.execute(select(MoveEvent).where(MoveEvent.unit_id == unit.id).order_by(MoveEvent.scheduled_date.desc())).scalars().all()
    uo = UnitOut.model_validate(unit)
    uo.tower_name = unit.tower.name if unit.tower else None
    show = can_see_contact(ctx, unit.project_id, unit.id)

    def person(u: User) -> dict[str, Any]:
        return {"phone": u.phone if show or u.id == ctx.user_id else mask_phone(u.phone),
                "email": u.email if show or u.id == ctx.user_id else mask_email(u.email),
                "login": login_status(u) if occ.can_manage_occupancy(ctx, unit) else None}

    return {
        "unit": uo,
        "owners": [OwnershipOut.model_validate(o).model_copy(update={"full_name": o.user.full_name, **person(o.user)})
                   for o in owners],
        "tenancies": [TenancyOut.model_validate(t).model_copy(update={"tenant_name": t.tenant.full_name,
                                                                       **person(t.tenant)}) for t in tenancies],
        "household": household_payload(db, ctx, hh) if hh else None,
        "move_events": [MoveEventOut.model_validate(e) for e in events],
    }


def residents_overview(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """One row per flat the caller may see residents of: owners, the current or pending tenant, people in the
    household, and how many of the people with a login have not signed in yet."""
    if db.get(Project, project_id) is None:
        raise NotFound()
    units = db.execute(ctx.apply(select(Unit).where(Unit.project_id == project_id), Unit, "view_residents")
                       .outerjoin(Tower, Tower.id == Unit.tower_id)
                       .order_by(Tower.name, Unit.floor, Unit.unit_number)).scalars().all()
    if not units:
        if not ctx.can("view_residents", project_id=project_id):
            raise NotFound()
        return []
    ids = [u.id for u in units]
    owners: dict[uuid.UUID, list[dict[str, Any]]] = {}
    pending_login: dict[uuid.UUID, set[uuid.UUID]] = {}
    for o, u in db.execute(select(UnitOwnership, User).join(User, User.id == UnitOwnership.user_id).where(
            UnitOwnership.unit_id.in_(ids), UnitOwnership.to_date.is_(None))
            .order_by(UnitOwnership.is_primary.desc(), UnitOwnership.from_date)):
        owners.setdefault(o.unit_id, []).append({"name": u.full_name, "resides": o.resides})
        if not u.password_hash:
            pending_login.setdefault(o.unit_id, set()).add(u.id)
    tenants: dict[uuid.UUID, dict[str, Any]] = {}
    for t, u in db.execute(select(Tenancy, User).join(User, User.id == Tenancy.tenant_user_id).where(
            Tenancy.unit_id.in_(ids), Tenancy.status.in_(["active", "pending_owner_approval"]))):
        tenants[t.unit_id] = {"name": u.full_name, "status": t.status, "lease_end": t.lease_end}
        if not u.password_hash:
            pending_login.setdefault(t.unit_id, set()).add(u.id)
    people: dict[uuid.UUID, int] = {}
    for m, u in db.execute(select(HouseholdMember, User).outerjoin(User, User.id == HouseholdMember.user_id).where(
            HouseholdMember.unit_id.in_(ids), HouseholdMember.is_active.is_(True))):
        people[m.unit_id] = people.get(m.unit_id, 0) + 1
        if u is not None and not u.password_hash:
            pending_login.setdefault(m.unit_id, set()).add(u.id)
    return [{"unit_id": u.id, "unit_number": u.unit_number, "tower_name": u.tower.name if u.tower else None,
             "floor": u.floor, "status": u.status, "owners": owners.get(u.id, []), "tenant": tenants.get(u.id),
             "people": people.get(u.id, 0), "not_signed_in": len(pending_login.get(u.id, ()))} for u in units]


def staff_payload(db: Session, rows) -> list[dict[str, Any]]:
    from app.modules.property.models import WorkOrder

    user_ids = [u.id for _, u in rows]
    open_jobs = dict(db.execute(select(WorkOrder.assignee_user_id, func.count()).where(
        WorkOrder.assignee_user_id.in_(user_ids or [uuid.uuid4()]),
        WorkOrder.status.in_(["assigned", "in_progress", "paused"])).group_by(WorkOrder.assignee_user_id)).all())
    return [{"id": sp.id, "user_id": u.id, "full_name": u.full_name, "project_id": sp.project_id,
             "staff_type": sp.staff_type, "skills": sp.skills or [], "vendor_id": sp.vendor_id,
             "is_active": sp.is_active, "open_jobs": open_jobs.get(u.id, 0)} for sp, u in rows]


# ------------------------------------------------------------------ attachments


def store_attachment(db: Session, ctx: AccessContext, *, data: bytes, filename: str, content_type: str, purpose: str,
                     unit_id: uuid.UUID | None, project_id: uuid.UUID | None, owner_type: str | None = None,
                     owner_id: uuid.UUID | None = None) -> Attachment:
    settings = get_settings()
    if len(data) == 0:
        raise ValidationFailed("Empty file")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise ValidationFailed(f"File exceeds {settings.max_upload_mb} MB")
    guessed = mimetypes.guess_type(filename)[0]
    ctype = content_type if content_type in ALLOWED_TYPES else guessed
    if ctype not in ALLOWED_TYPES:
        raise ValidationFailed("File type not allowed")
    if purpose == "staff_id_document" and not settings.allow_staff_id_documents:
        raise ValidationFailed("Domestic staff ID document upload is disabled by policy")
    if purpose not in PURPOSE_PERMISSION and purpose not in RESTRICTED_PURPOSES:
        raise ValidationFailed("Unknown attachment purpose")
    if unit_id:
        unit = db.get(Unit, unit_id)
        probe = {"project_id": unit.project_id, "tower_id": unit.tower_id, "unit_id": unit.id} if unit else {}
        purpose_perm = PURPOSE_PERMISSION.get(purpose)
        if unit is None or not (unit.id in ctx.unit_ids or ctx.can("view_units", **probe)
                                or (purpose_perm is not None and ctx.can(purpose_perm, **probe))):
            raise NotFound()
        project_id = unit.project_id
    elif project_id and project_id not in ctx.member_project_ids and not ctx.is_company_wide:
        raise NotFound()
    scan = get_scanner().scan(data, filename)
    if scan == "infected":
        raise ValidationFailed("File failed malware scan")
    key = f"{(project_id or 'company')}/{uuid.uuid4().hex}"
    get_storage().put(key, data, ctype)
    att = Attachment(project_id=project_id, unit_id=unit_id, owner_type=owner_type, owner_id=owner_id, purpose=purpose,
                     storage_key=key, filename=filename[:255], content_type=ctype, size_bytes=len(data),
                     checksum_sha256=sha256_hex(data), scan_status=scan, uploaded_by=ctx.user_id)
    db.add(att)
    db.flush()
    audit(db, ctx, "attachment.uploaded", "attachment", att.id, project_id=project_id,
          changes={"purpose": purpose, "filename": filename, "size": len(data)})
    return att


def can_access_attachment(db: Session, ctx: AccessContext, att: Attachment) -> bool:
    if att.uploaded_by == ctx.user_id:
        return True
    if att.purpose in RESTRICTED_PURPOSES:
        return False
    perm = PURPOSE_PERMISSION.get(att.purpose)
    if att.unit_id:
        # Unit-attached files never fall back to project-level content visibility (no neighbour leaks).
        unit = db.get(Unit, att.unit_id)
        if unit is None:
            return False
        return ctx.can(perm or "view_units", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id) or \
            (perm is None and unit.id in ctx.unit_ids) or \
            (perm is not None and unit.id in ctx.unit_ids_for(perm))
    if perm is None:
        return att.project_id is None or att.project_id in ctx.member_project_ids or ctx.is_company_wide
    return ctx.can(perm, project_id=att.project_id)


def signed_url_for(att: Attachment) -> dict[str, Any]:
    s = get_settings()
    return {"url": get_storage().signed_url(att.storage_key, att.filename, s.signed_url_seconds),
            "expires_in": s.signed_url_seconds, "filename": att.filename}


def attachment_signed_url(db: Session, ctx: AccessContext, attachment_id: uuid.UUID) -> dict[str, Any]:
    att = db.get(Attachment, attachment_id)
    if att is None or not can_access_attachment(db, ctx, att):
        raise NotFound()
    return signed_url_for(att)


def serve_local_file(db: Session, token: str) -> Response:
    key = LocalStorage.verify_token(token)
    att = db.execute(select(Attachment).where(Attachment.storage_key == key)).scalar_one_or_none()
    if att is None:
        raise NotFound()
    data = get_storage().get(key)
    return Response(content=data, media_type=att.content_type, headers={
        "Content-Disposition": f'inline; filename="{att.filename}"', "Cache-Control": "private, max-age=60",
        "X-Content-Type-Options": "nosniff"})


# ------------------------------------------------------------------ notifications


def unread_count(db: Session, user_id: uuid.UUID) -> int:
    return db.execute(select(func.count()).select_from(Notification).where(
        Notification.user_id == user_id, Notification.read_at.is_(None))).scalar_one()


def mark_read(db: Session, user_id: uuid.UUID, notification_id: uuid.UUID | None) -> None:
    stmt = update(Notification).where(Notification.user_id == user_id, Notification.read_at.is_(None))
    if notification_id:
        if db.execute(select(Notification.id).where(Notification.id == notification_id,
                                                    Notification.user_id == user_id)).first() is None:
            raise NotFound()
        stmt = stmt.where(Notification.id == notification_id)
    db.execute(stmt.values(read_at=utcnow()))


def get_prefs(db: Session, user_id: uuid.UUID) -> dict[str, Any]:
    p = db.execute(select(NotificationPreference).where(NotificationPreference.user_id == user_id)).scalar_one_or_none()
    if p is None:
        return {"channels": {}, "quiet_hours_start": None, "quiet_hours_end": None}
    return {"channels": p.channels, "quiet_hours_start": p.quiet_hours_start, "quiet_hours_end": p.quiet_hours_end}


def set_prefs(db: Session, user_id: uuid.UUID, data: NotificationPrefsIn) -> dict[str, Any]:
    p = db.execute(select(NotificationPreference).where(NotificationPreference.user_id == user_id)).scalar_one_or_none()
    if p is None:
        p = NotificationPreference(user_id=user_id)
        db.add(p)
    p.channels = data.channels
    p.quiet_hours_start, p.quiet_hours_end = data.quiet_hours_start, data.quiet_hours_end
    db.flush()
    return get_prefs(db, user_id)


# ------------------------------------------------------------------ approvals


def _approval_out(db: Session, ctx: AccessContext, a: ActionApproval) -> dict[str, Any]:
    out = ApprovalOut.model_validate(a).model_dump()
    if a.requested_by:
        u = db.get(User, a.requested_by)
        out["requested_by_name"] = u.full_name if u else None
    out["can_decide"] = a.status == "pending" and a.requested_by != ctx.user_id and approval_engine.can_decide(ctx, a)
    return out


def list_approvals(db: Session, ctx: AccessContext, *, status: str | None, project_id: uuid.UUID | None,
                   page: PageParams) -> dict[str, Any]:
    stmt = select(ActionApproval).where(approval_engine.visible_clause(ctx)).order_by(ActionApproval.created_at.desc())
    if status and status != "all":
        stmt = stmt.where(ActionApproval.status == status)
    if project_id:
        stmt = stmt.where(ActionApproval.project_id == project_id)
    return paginate(db, stmt, page, lambda a: _approval_out(db, ctx, a))


def get_approval(db: Session, ctx: AccessContext, approval_id: uuid.UUID) -> dict[str, Any]:
    a = db.execute(select(ActionApproval).where(ActionApproval.id == approval_id,
                                                approval_engine.visible_clause(ctx))).scalar_one_or_none()
    if a is None:
        raise NotFound()
    return _approval_out(db, ctx, a)


def decide_approval(db: Session, ctx: AccessContext, approval_id: uuid.UUID, approve: bool,
                    data: ApprovalDecisionIn) -> dict[str, Any]:
    a = approval_engine.decide(db, ctx, approval_id, approve=approve, note=data.note, expected_hash=data.params_hash)
    return _approval_out(db, ctx, a)


# ------------------------------------------------------------------ privacy


def list_data_requests(db: Session, ctx: AccessContext) -> list[DataRequest]:
    return list(db.execute(select(DataRequest).where(DataRequest.user_id == ctx.user_id)
                           .order_by(DataRequest.created_at.desc())).scalars())


def create_data_request(db: Session, ctx: AccessContext, data: DataRequestIn) -> DataRequest:
    r = DataRequest(user_id=ctx.user_id, request_type=data.request_type, notes=data.notes)
    if data.request_type == "export":
        r.status, r.completed_at = "completed", utcnow()  # the export is generated on demand via /privacy/export
    db.add(r)
    db.flush()
    audit(db, ctx, f"privacy.{data.request_type}_requested", "data_request", r.id)
    if data.request_type == "deletion":
        from app.modules.notifications.service import notify
        from app.modules.platform_core.recipients import users_with_permission

        managers: list[uuid.UUID] = []
        for pid in ctx.member_project_ids:
            managers += users_with_permission(db, "manage_occupancy", project_id=pid, exclude_company=True)
        notify(db, managers, title="Data deletion request received", category="privacy",
               body="A resident has requested deletion of personal data. Financial records are retained as required by law.")
    return r


def export_my_data(db: Session, ctx: AccessContext) -> dict[str, Any]:
    """Personal data export (JSON) of the signed-in user's own records."""
    from app.modules.billing.models import LedgerEntry
    from app.modules.community.models import GateEntry, VisitorPass
    from app.modules.property.models import ServiceRequest

    u = ctx.user
    audit(db, ctx, "privacy.export_generated", "user", u.id)
    unit_ids = list(ctx.unit_ids) or [uuid.uuid4()]

    def rows(model, *conds, limit=1000):
        return [{k: (str(v) if v is not None and not isinstance(v, (int, bool, float, str, list, dict)) else v)
                 for k, v in r.to_dict().items()} for r in db.execute(select(model).where(*conds).limit(limit)).scalars()]

    return {
        "generated_at": utcnow().isoformat(),
        "profile": {"id": str(u.id), "full_name": u.full_name, "email": u.email, "phone": u.phone},
        "role_grants": [{"role": g.role_name, "scope_type": g.scope_type, "scope_id": str(g.scope_id)} for g in ctx.grants],
        "household_memberships": rows(HouseholdMember, HouseholdMember.user_id == u.id),
        "service_requests": rows(ServiceRequest, ServiceRequest.raised_by == u.id),
        "visitor_passes_created": rows(VisitorPass, VisitorPass.created_by == u.id),
        "gate_entries_for_my_units": rows(GateEntry, GateEntry.unit_id.in_(unit_ids)),
        "ledger_for_my_units": rows(LedgerEntry, LedgerEntry.unit_id.in_(unit_ids)),
        "consents": rows(ConsentRecord, ConsentRecord.user_id == u.id),
    }


def get_consents(db: Session, user_id: uuid.UUID) -> dict[str, bool]:
    out: dict[str, bool] = {"directory_listing": False, "marketing_notices": False}
    for c in db.execute(select(ConsentRecord).where(ConsentRecord.user_id == user_id).order_by(ConsentRecord.created_at)).scalars():
        out[c.consent_type] = c.granted
    return out


def set_consent(db: Session, ctx: AccessContext, data: ConsentIn) -> dict[str, bool]:
    db.add(ConsentRecord(user_id=ctx.user_id, consent_type=data.consent_type, granted=data.granted))
    audit(db, ctx, "privacy.consent_recorded", "consent", None, changes=data.model_dump())
    db.flush()
    return get_consents(db, ctx.user_id)
