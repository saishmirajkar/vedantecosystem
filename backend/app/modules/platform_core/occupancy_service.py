"""Occupancy: ownerships, tenancies (owner approval), households, members with delegated permissions, move events.

History is preserved: ending an ownership/tenancy/household sets end dates and deactivates role assignments; nothing
is deleted.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Conflict, Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.utils import local_today, normalize_phone, utcnow
from app.modules.notifications.service import notify
from app.modules.platform_core import auth_service
from app.modules.platform_core.approvals import ApprovalHandler, register_handler, request_approval
from app.modules.platform_core.models import (
    ActionApproval,
    Household,
    HouseholdMember,
    MoveEvent,
    Role,
    Tenancy,
    Unit,
    UnitOwnership,
    User,
    UserRoleAssignment,
)
from app.modules.platform_core.rbac_defaults import DEFAULT_MEMBER_PERMISSIONS, DELEGABLE_PERMISSIONS
from app.modules.platform_core.schemas import (
    HouseholdMemberIn,
    HouseholdMemberUpdate,
    HouseholdUpdate,
    MoveEventIn,
    OwnershipIn,
    RoleAssignmentIn,
    TenancyIn,
)
from app.modules.platform_core.service import (
    assign_role,
    get_or_create_user,
    project_settings,
    project_timezone,
)


def _unit(db: Session, unit_id: uuid.UUID) -> Unit:
    u = db.get(Unit, unit_id)
    if u is None:
        raise NotFound()
    return u


def _today(db: Session, unit: Unit) -> date:
    return local_today(project_timezone(db, unit.project_id))


def can_manage_occupancy(ctx: AccessContext, unit: Unit) -> bool:
    return ctx.can("manage_occupancy", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id)


def is_unit_owner(db: Session, user_id: uuid.UUID, unit_id: uuid.UUID) -> bool:
    return db.execute(select(UnitOwnership.id).where(UnitOwnership.unit_id == unit_id, UnitOwnership.user_id == user_id,
                                                     UnitOwnership.to_date.is_(None))).first() is not None


def active_household(db: Session, unit_id: uuid.UUID) -> Household | None:
    return db.execute(select(Household).where(Household.unit_id == unit_id, Household.active_to.is_(None))
                      .order_by(Household.active_from.desc()).limit(1)).scalar_one_or_none()


def households_of_user(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return [r for (r,) in db.execute(select(HouseholdMember.household_id).where(
        HouseholdMember.user_id == user_id, HouseholdMember.is_active.is_(True)))]


def _deactivate_assignments(db: Session, source_id: uuid.UUID) -> None:
    db.execute(update(UserRoleAssignment).where(UserRoleAssignment.source_id == source_id,
                                                UserRoleAssignment.is_active.is_(True))
               .values(is_active=False, ends_at=utcnow()))


def _start_household(db: Session, ctx: AccessContext | None, unit: Unit, primary: User, name: str | None = None
                     ) -> Household:
    prev = active_household(db, unit.id)
    today = _today(db, unit)
    if prev is not None:
        end_household(db, ctx, prev, today)
    hh = Household(unit_id=unit.id, project_id=unit.project_id, name=name or f"{primary.full_name} household",
                   primary_user_id=primary.id, active_from=today, created_by=getattr(ctx, "user_id", None))
    db.add(hh)
    db.flush()
    return hh


def end_household(db: Session, ctx: AccessContext | None, hh: Household, on: date) -> None:
    hh.active_to = on
    for m in db.execute(select(HouseholdMember).where(HouseholdMember.household_id == hh.id,
                                                      HouseholdMember.is_active.is_(True))).scalars():
        m.is_active, m.to_date = False, on
        _deactivate_assignments(db, m.id)
    audit(db, ctx, "household.ended", "household", hh.id, project_id=hh.project_id)


def _add_member_row(db: Session, ctx: AccessContext | None, hh: Household, *, full_name: str, user_id: uuid.UUID | None,
                    member_type: str, relation: str | None = None, phone: str | None = None,
                    email: str | None = None, delegated: list[str] | None = None) -> HouseholdMember:
    m = HouseholdMember(household_id=hh.id, unit_id=hh.unit_id, project_id=hh.project_id, user_id=user_id,
                        full_name=full_name, relation=relation, phone=phone, email=email, member_type=member_type,
                        delegated_permissions=delegated, from_date=hh.active_from if hh.active_from else date.today(),
                        created_by=getattr(ctx, "user_id", None))
    db.add(m)
    db.flush()
    return m


# ------------------------------------------------------------------ ownership


def add_ownership(db: Session, ctx: AccessContext, unit_id: uuid.UUID, data: OwnershipIn) -> tuple[UnitOwnership, str | None]:
    unit = _unit(db, unit_id)
    if not can_manage_occupancy(ctx, unit):
        raise NotFound() if not ctx.can("view_units", project_id=unit.project_id, unit_id=unit.id) else Forbidden()
    if data.user_id:
        user = db.get(User, data.user_id)
        if user is None:
            raise ValidationFailed("Unknown user")
        created = False
    else:
        user, created = get_or_create_user(db, full_name=data.full_name, email=data.email, phone=data.phone)
    if is_unit_owner(db, user.id, unit.id):
        raise Conflict("This person is already an owner of the unit")
    own = UnitOwnership(unit_id=unit.id, project_id=unit.project_id, user_id=user.id, share_percent=data.share_percent,
                        is_primary=data.is_primary, resides=data.resides, from_date=data.from_date,
                        created_by=ctx.user_id)
    db.add(own)
    db.flush()
    role_key = "resident_owner" if data.resides else "non_resident_owner"
    tenanted = db.execute(select(Tenancy.id).where(Tenancy.unit_id == unit.id, Tenancy.status == "active")).first()
    if tenanted:
        role_key = "non_resident_owner"
    assign_role(db, ctx, user, RoleAssignmentIn(role_key=role_key, scope_type="unit", scope_id=unit.id),
                source="ownership", source_id=own.id, skip_checks=True)
    if data.resides and not tenanted:
        hh = active_household(db, unit.id) or _start_household(db, ctx, unit, user)
        _add_member_row(db, ctx, hh, full_name=user.full_name, user_id=user.id, member_type="owner",
                        relation="owner", phone=user.phone, email=user.email)
        unit.status = "owner_occupied"
    link = auth_service.create_invite(db, user) if (created and data.send_invite) else None
    audit(db, ctx, "ownership.added", "unit_ownership", own.id, project_id=unit.project_id,
          changes={"unit_id": unit.id, "user_id": user.id, "resides": data.resides})
    return own, link


def end_ownership(db: Session, ctx: AccessContext, ownership_id: uuid.UUID) -> UnitOwnership:
    own = db.get(UnitOwnership, ownership_id)
    if own is None:
        raise NotFound()
    unit = _unit(db, own.unit_id)
    if not can_manage_occupancy(ctx, unit):
        raise NotFound()
    if own.to_date is not None:
        raise InvalidTransition("Ownership already ended")
    own.to_date = _today(db, unit)
    _deactivate_assignments(db, own.id)
    for m in db.execute(select(HouseholdMember).where(HouseholdMember.unit_id == unit.id,
                                                      HouseholdMember.user_id == own.user_id,
                                                      HouseholdMember.is_active.is_(True))).scalars():
        m.is_active, m.to_date = False, own.to_date
    audit(db, ctx, "ownership.ended", "unit_ownership", own.id, project_id=unit.project_id)
    return own


# ------------------------------------------------------------------ tenancy


def _clip_tenant_permissions(db: Session, unit: Unit, requested: list[str] | None) -> list[str]:
    max_perms = set(project_settings(db, unit.project_id).tenant_max_permissions) & DELEGABLE_PERMISSIONS
    if requested is None:
        return sorted(max_perms)
    unknown = set(requested) - DELEGABLE_PERMISSIONS
    if unknown:
        raise ValidationFailed(f"Permissions cannot be granted to tenants: {sorted(unknown)}")
    return sorted(set(requested) & max_perms)


def primary_owner(db: Session, unit_id: uuid.UUID) -> UnitOwnership | None:
    return db.execute(select(UnitOwnership).where(UnitOwnership.unit_id == unit_id, UnitOwnership.to_date.is_(None))
                      .order_by(UnitOwnership.is_primary.desc(), UnitOwnership.from_date).limit(1)).scalar_one_or_none()


def create_tenancy(db: Session, ctx: AccessContext, data: TenancyIn) -> tuple[Tenancy, str | None]:
    unit = _unit(db, data.unit_id)
    by_owner = is_unit_owner(db, ctx.user_id, unit.id)
    if not (by_owner or can_manage_occupancy(ctx, unit)):
        raise NotFound()
    if db.execute(select(Tenancy.id).where(Tenancy.unit_id == unit.id,
                                           Tenancy.status.in_(["active", "pending_owner_approval"]))).first():
        raise Conflict("The unit already has an active or pending tenancy")
    if data.lease_end and data.lease_end <= data.lease_start:
        raise ValidationFailed("Lease end must be after lease start")
    perms = _clip_tenant_permissions(db, unit, data.granted_permissions)
    tenant, created = get_or_create_user(db, full_name=data.full_name, email=data.email, phone=data.phone)
    t = Tenancy(unit_id=unit.id, project_id=unit.project_id, tenant_user_id=tenant.id, lease_start=data.lease_start,
                lease_end=data.lease_end, granted_permissions=perms, created_by=ctx.user_id)
    db.add(t)
    db.flush()
    audit(db, ctx, "tenancy.created", "tenancy", t.id, project_id=unit.project_id,
          changes={"tenant_user_id": tenant.id, "by_owner": by_owner, "permissions": perms})
    if by_owner:
        _activate_tenancy(db, ctx, t)  # the owner's own action is their approval
    else:
        owner = primary_owner(db, unit.id)
        if owner is None:
            _activate_tenancy(db, ctx, t)  # vacant unit managed by the manager: no owner to approve
        else:
            a = request_approval(db, ctx, action_type="tenancy.activate", title=f"Tenant onboarding for {unit.unit_number}",
                                 params={"tenancy_id": str(t.id), "tenant_user_id": str(tenant.id),
                                         "tenant_name": tenant.full_name, "unit_number": unit.unit_number,
                                         "permissions": perms, "lease_start": str(data.lease_start)},
                                 required_permission="manage_household", project_id=unit.project_id, unit_id=unit.id,
                                 entity_type="tenancy", entity_id=t.id, approver_user_id=owner.user_id,
                                 expires_in_hours=24 * 7)
            t.approval_id = a.id
    link = auth_service.create_invite(db, tenant) if (created and data.send_invite) else None
    return t, link


def _activate_tenancy(db: Session, ctx: AccessContext | None, t: Tenancy) -> None:
    unit = _unit(db, t.unit_id)
    tenant = db.get(User, t.tenant_user_id)
    assert tenant is not None
    t.status = "active"
    assign_role(db, ctx, tenant, RoleAssignmentIn(role_key="tenant", scope_type="unit", scope_id=unit.id,
                                                  permission_limit=t.granted_permissions),
                source="tenancy", source_id=t.id, skip_checks=True)
    # Owners no longer live in the unit: switch resident-owner grants to non-resident-owner (household privacy).
    nro = db.execute(select(Role).where(Role.key == "non_resident_owner")).scalar_one()
    ro = db.execute(select(Role).where(Role.key == "resident_owner")).scalar_one()
    for own in db.execute(select(UnitOwnership).where(UnitOwnership.unit_id == unit.id,
                                                      UnitOwnership.to_date.is_(None))).scalars():
        own.resides = False
        db.execute(update(UserRoleAssignment).where(UserRoleAssignment.source_id == own.id,
                                                    UserRoleAssignment.role_id == ro.id,
                                                    UserRoleAssignment.is_active.is_(True)).values(role_id=nro.id))
    hh = _start_household(db, ctx, unit, tenant)
    _add_member_row(db, ctx, hh, full_name=tenant.full_name, user_id=tenant.id, member_type="tenant", relation="tenant",
                    phone=tenant.phone, email=tenant.email)
    unit.status = "tenanted"
    notify(db, [tenant.id], title=f"Welcome to {unit.unit_number}", category="occupancy", project_id=unit.project_id)
    audit(db, ctx, "tenancy.activated", "tenancy", t.id, project_id=unit.project_id)


def _approve_tenancy(db: Session, ctx: AccessContext, a: ActionApproval) -> dict:
    t = db.get(Tenancy, uuid.UUID(a.params["tenancy_id"]))
    if t is None or t.status != "pending_owner_approval":
        raise InvalidTransition("Tenancy is no longer pending")
    if sorted(t.granted_permissions or []) != sorted(a.params["permissions"]):
        raise Conflict("Tenancy parameters changed", code="approval_params_changed")
    _activate_tenancy(db, ctx, t)
    return {"tenancy_id": str(t.id), "status": t.status}


def _reject_tenancy(db: Session, ctx: AccessContext | None, a: ActionApproval) -> None:
    t = db.get(Tenancy, uuid.UUID(a.params["tenancy_id"]))
    if t and t.status == "pending_owner_approval":
        t.status = "rejected"


register_handler(ApprovalHandler("tenancy.activate", execute=_approve_tenancy, on_reject=_reject_tenancy))


def end_tenancy(db: Session, ctx: AccessContext, tenancy_id: uuid.UUID) -> Tenancy:
    t = db.get(Tenancy, tenancy_id)
    if t is None:
        raise NotFound()
    unit = _unit(db, t.unit_id)
    if not (can_manage_occupancy(ctx, unit) or is_unit_owner(db, ctx.user_id, unit.id)):
        raise NotFound()
    if t.status != "active":
        raise InvalidTransition(f"Tenancy is {t.status}")
    today = _today(db, unit)
    t.status, t.ended_at = "ended", utcnow()
    if not t.lease_end or t.lease_end > today:
        t.lease_end = today
    _deactivate_assignments(db, t.id)
    hh = active_household(db, unit.id)
    if hh is not None and hh.primary_user_id == t.tenant_user_id:
        end_household(db, ctx, hh, today)
    unit.status = "vacant"
    audit(db, ctx, "tenancy.ended", "tenancy", t.id, project_id=unit.project_id)
    return t


# ------------------------------------------------------------------ household & members


def get_household(db: Session, ctx: AccessContext, household_id: uuid.UUID) -> Household:
    hh = db.get(Household, household_id)
    if hh is None:
        raise NotFound()
    unit = _unit(db, hh.unit_id)
    if not (ctx.can("view_household", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id)
            or ctx.can("view_residents", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id)):
        raise NotFound()
    return hh


def _can_manage_household(ctx: AccessContext, unit: Unit) -> bool:
    return ctx.can("manage_household", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id) or \
        can_manage_occupancy(ctx, unit)


def update_household(db: Session, ctx: AccessContext, household_id: uuid.UUID, data: HouseholdUpdate) -> Household:
    hh = get_household(db, ctx, household_id)
    unit = _unit(db, hh.unit_id)
    if not _can_manage_household(ctx, unit):
        raise Forbidden()
    if data.name is not None:
        hh.name = data.name
    if data.emergency_contacts is not None:
        hh.emergency_contacts = data.emergency_contacts
    audit(db, ctx, "household.updated", "household", hh.id, project_id=hh.project_id)
    return hh


def _delegation_limit(db: Session, ctx: AccessContext, unit: Unit, requested: list[str] | None) -> list[str]:
    requested = list(DEFAULT_MEMBER_PERMISSIONS) if requested is None else requested
    unknown = set(requested) - DELEGABLE_PERMISSIONS
    if unknown:
        raise ValidationFailed(f"Permissions cannot be delegated: {sorted(unknown)}")
    if can_manage_occupancy(ctx, unit):
        return sorted(set(requested))
    # A resident can only delegate what they themselves hold on this unit.
    own = {p for p in requested if ctx.can(p, project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id)}
    denied = set(requested) - own
    if denied:
        raise Forbidden(f"You cannot delegate permissions you do not hold: {sorted(denied)}")
    return sorted(own)


def add_member(db: Session, ctx: AccessContext, household_id: uuid.UUID, data: HouseholdMemberIn
               ) -> tuple[HouseholdMember, str | None]:
    hh = get_household(db, ctx, household_id)
    if hh.active_to is not None:
        raise InvalidTransition("Household is no longer active")
    unit = _unit(db, hh.unit_id)
    if not _can_manage_household(ctx, unit):
        raise Forbidden()
    delegated = _delegation_limit(db, ctx, unit, data.delegated_permissions) if data.create_login else None
    user = None
    link = None
    if data.create_login:
        if not data.email and not data.phone:
            raise ValidationFailed("Email or phone is required to create a login")
        user, created = get_or_create_user(db, full_name=data.full_name, email=data.email, phone=data.phone)
        if created:
            link = auth_service.create_invite(db, user)
    m = _add_member_row(db, ctx, hh, full_name=data.full_name, user_id=user.id if user else None,
                        member_type=data.member_type, relation=data.relation, phone=normalize_phone(data.phone),
                        email=data.email or None,
                        delegated=delegated)
    if user:
        assign_role(db, ctx, user, RoleAssignmentIn(role_key="household_member", scope_type="unit", scope_id=unit.id,
                                                    permission_limit=delegated),
                    source="household_member", source_id=m.id, skip_checks=True)
    audit(db, ctx, "household_member.added", "household_member", m.id, project_id=hh.project_id,
          changes={"full_name": data.full_name, "delegated": delegated})
    return m, link


def update_member(db: Session, ctx: AccessContext, member_id: uuid.UUID, data: HouseholdMemberUpdate) -> HouseholdMember:
    m = db.get(HouseholdMember, member_id)
    if m is None or not m.is_active:
        raise NotFound()
    hh = get_household(db, ctx, m.household_id)
    unit = _unit(db, hh.unit_id)
    if not _can_manage_household(ctx, unit):
        raise Forbidden()
    if m.member_type in ("owner", "tenant") and data.delegated_permissions is not None:
        raise ValidationFailed("Owner and tenant permissions come from their role, not delegation")
    if data.relation is not None:
        m.relation = data.relation
    if data.phone is not None:
        m.phone = data.phone
    if data.delegated_permissions is not None:
        limit = _delegation_limit(db, ctx, unit, data.delegated_permissions)
        m.delegated_permissions = limit
        db.execute(update(UserRoleAssignment).where(UserRoleAssignment.source_id == m.id,
                                                    UserRoleAssignment.is_active.is_(True))
                   .values(permission_limit=limit))
    audit(db, ctx, "household_member.updated", "household_member", m.id, project_id=m.project_id,
          changes=data.model_dump(exclude_unset=True))
    return m


def remove_member(db: Session, ctx: AccessContext, member_id: uuid.UUID) -> None:
    m = db.get(HouseholdMember, member_id)
    if m is None or not m.is_active:
        raise NotFound()
    hh = get_household(db, ctx, m.household_id)
    unit = _unit(db, hh.unit_id)
    if not _can_manage_household(ctx, unit):
        raise Forbidden()
    if m.member_type in ("owner", "tenant"):
        raise ValidationFailed("End the ownership or tenancy to remove an owner or tenant")
    m.is_active, m.to_date = False, _today(db, unit)
    _deactivate_assignments(db, m.id)
    audit(db, ctx, "household_member.removed", "household_member", m.id, project_id=m.project_id)


def resend_invite(db: Session, ctx: AccessContext, user_id: uuid.UUID) -> str:
    """A fresh sign-in link for a resident who has not set a password yet. Allowed to whoever manages occupancy of
    one of their flats; the old link stops working."""
    user = db.get(User, user_id)
    if user is None:
        raise NotFound()
    units = {u for (u,) in db.execute(select(UnitOwnership.unit_id).where(
        UnitOwnership.user_id == user.id, UnitOwnership.to_date.is_(None)))}
    units |= {u for (u,) in db.execute(select(Tenancy.unit_id).where(
        Tenancy.tenant_user_id == user.id, Tenancy.status.in_(["active", "pending_owner_approval"])))}
    units |= {u for (u,) in db.execute(select(HouseholdMember.unit_id).where(
        HouseholdMember.user_id == user.id, HouseholdMember.is_active.is_(True)))}
    if not any(can_manage_occupancy(ctx, _unit(db, u)) for u in units):
        raise NotFound()
    if user.password_hash:
        raise Conflict(f"{user.full_name} has already set a password and can sign in")
    if not user.email and not user.phone:
        raise ValidationFailed("Add an email or phone first")
    link = auth_service.create_invite(db, user)
    audit(db, ctx, "user.invite_sent", "user", user.id)
    return link


# ------------------------------------------------------------------ move events


def create_move_event(db: Session, ctx: AccessContext, data: MoveEventIn) -> MoveEvent:
    unit = _unit(db, data.unit_id)
    if not can_manage_occupancy(ctx, unit):
        raise NotFound()
    hh = active_household(db, unit.id)
    ev = MoveEvent(unit_id=unit.id, project_id=unit.project_id, household_id=hh.id if hh else None,
                   event_type=data.event_type, scheduled_date=data.scheduled_date, notes=data.notes,
                   created_by=ctx.user_id)
    db.add(ev)
    db.flush()
    audit(db, ctx, "move_event.created", "move_event", ev.id, project_id=unit.project_id, changes=data.model_dump())
    return ev


def complete_move_event(db: Session, ctx: AccessContext, event_id: uuid.UUID) -> MoveEvent:
    ev = db.get(MoveEvent, event_id)
    if ev is None:
        raise NotFound()
    unit = _unit(db, ev.unit_id)
    if not can_manage_occupancy(ctx, unit):
        raise NotFound()
    if ev.status != "scheduled":
        raise InvalidTransition(f"Move event is {ev.status}")
    ev.status, ev.completed_at = "completed", utcnow()
    if ev.event_type == "move_out":
        active_tenancy = db.execute(select(Tenancy).where(Tenancy.unit_id == unit.id, Tenancy.status == "active")
                                    ).scalar_one_or_none()
        if active_tenancy:
            end_tenancy(db, ctx, active_tenancy.id)
        else:
            hh = active_household(db, unit.id)
            if hh:
                end_household(db, ctx, hh, _today(db, unit))
            unit.status = "vacant"
    audit(db, ctx, "move_event.completed", "move_event", ev.id, project_id=unit.project_id)
    return ev
