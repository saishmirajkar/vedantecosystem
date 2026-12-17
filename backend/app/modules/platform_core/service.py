"""Platform core services: RBAC sync, company setup, property hierarchy, users, roles, vendors, staff."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit, diff
from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.core.scope import AccessContext, get_scoped_or_404
from app.core.security import hash_password
from app.core.utils import normalize_phone
from app.modules.platform_core import auth_service
from app.modules.platform_core.models import (
    CommonArea,
    Company,
    ParkingSlot,
    Permission,
    Project,
    Role,
    RolePermission,
    StaffProfile,
    Tower,
    Unit,
    UnitType,
    User,
    UserRoleAssignment,
    Vendor,
)
from app.modules.platform_core.project_settings import ProjectSettings, load_settings
from app.modules.platform_core.rbac_defaults import PERMISSIONS, ROLES
from app.modules.platform_core.schemas import (
    CommonAreaIn,
    CompanyUpdate,
    ParkingSlotIn,
    ProjectIn,
    ProjectUpdate,
    RoleAssignmentIn,
    RoleIn,
    RoleUpdate,
    SetupIn,
    TowerIn,
    UnitIn,
    UnitTypeIn,
    UnitUpdate,
    UserCreate,
    VendorIn,
    VendorUpdate,
)

# ------------------------------------------------------------------ RBAC seed


def sync_rbac(db: Session, reset_system_roles: bool = False) -> None:
    """Create missing permissions and default roles. Existing (possibly client-edited) roles are left alone unless
    `reset_system_roles` is set."""
    existing = {p.key: p for p in db.execute(select(Permission)).scalars()}
    for key, (group, desc) in PERMISSIONS.items():
        if key not in existing:
            db.add(Permission(key=key, group=group, description=desc))
        else:
            existing[key].group, existing[key].description = group, desc
    db.flush()
    roles = {r.key: r for r in db.execute(select(Role)).scalars()}
    for key, spec in ROLES.items():
        role = roles.get(key)
        if role is None:
            role = Role(key=key, name=spec["name"], description=spec["description"], is_system=True,
                        default_scope_type=spec["scope"], shell=spec["shell"])
            role.permissions = [RolePermission(permission_key=p) for p in sorted(spec["permissions"])]
            db.add(role)
        elif reset_system_roles:
            role.permissions = [RolePermission(permission_key=p) for p in sorted(spec["permissions"])]
            role.shell = spec["shell"]
    db.flush()


def role_by_key(db: Session, key: str) -> Role:
    role = db.execute(select(Role).where(Role.key == key)).scalar_one_or_none()
    if role is None:
        raise ValidationFailed(f"Unknown role '{key}'")
    return role


# ------------------------------------------------------------------ company & setup


def get_company(db: Session) -> Company | None:
    return db.execute(select(Company).order_by(Company.created_at).limit(1)).scalar_one_or_none()


def require_company(db: Session) -> Company:
    c = get_company(db)
    if c is None:
        raise NotFound("Company is not set up yet")
    return c


def setup_initialize(db: Session, data: SetupIn) -> tuple[Company, User]:
    if get_company(db) is not None:
        raise Conflict("Setup has already been completed", code="already_initialized")
    sync_rbac(db)
    from app.orchestrator.agent_registry import sync_registry  # lazy: the AI layer depends on core, not vice versa

    sync_registry(db)
    company = Company(**{k: v for k, v in data.company.model_dump(exclude_none=True).items()})
    if not company.name:
        raise ValidationFailed("Company name is required")
    company.setup_completed = True
    db.add(company)
    if auth_service.find_user(db, data.admin_email):
        raise Conflict("A user with this email already exists")
    admin = User(full_name=data.admin_full_name, email=data.admin_email, password_hash=hash_password(data.admin_password))
    db.add(admin)
    db.flush()
    db.add(UserRoleAssignment(user_id=admin.id, role_id=role_by_key(db, "super_admin").id, scope_type="company"))
    ensure_in_house_team(db)
    audit(db, None, "setup.initialized", "company", company.id, actor_type="system")
    db.flush()
    return company, admin


#: Name of the maintenance team record created at setup. Field staff have no login in this edition: jobs go to this
#: team or to a vendor firm, and the facility manager records the work.
IN_HOUSE_TEAM = "In-house maintenance team"
IN_HOUSE_SERVICES = ["plumbing", "electrical", "carpentry", "civil", "painting", "housekeeping"]


def ensure_in_house_team(db: Session) -> Vendor:
    team = db.execute(select(Vendor).where(Vendor.is_in_house.is_(True), Vendor.is_individual.is_(False))
                      .order_by(Vendor.created_at)).scalars().first()
    if team is None:
        team = Vendor(name=IN_HOUSE_TEAM, services=list(IN_HOUSE_SERVICES), kyc_status="verified", is_in_house=True)
        db.add(team)
        db.flush()
    return team


def update_company(db: Session, ctx: AccessContext, data: CompanyUpdate) -> Company:
    if not ctx.can("manage_company"):
        raise Forbidden()
    company = require_company(db)
    changes = diff(company, data.model_dump(exclude_unset=True))
    audit(db, ctx, "company.updated", "company", company.id, changes=changes)
    return company


def project_timezone(db: Session, project: Project | uuid.UUID) -> str:
    if not isinstance(project, Project):
        project = db.get(Project, project)
    s = load_settings(project.settings if project else None)
    if s.timezone:
        return s.timezone
    c = get_company(db)
    return c.timezone if c else "UTC"


def project_settings(db: Session, project_id: uuid.UUID) -> ProjectSettings:
    p = db.get(Project, project_id)
    return load_settings(p.settings if p else None)


# ------------------------------------------------------------------ projects / towers / units


def list_projects(db: Session, ctx: AccessContext) -> list[Project]:
    ids = ctx.project_ids_for("view_projects")
    stmt = select(Project).order_by(Project.name)
    if ids is not None:
        stmt = stmt.where(Project.id.in_(ids or {uuid.uuid4()}))
    return list(db.execute(stmt).scalars())


def get_project(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> Project:
    p = db.get(Project, project_id)
    if p is None or not ctx.can("view_projects", project_id=p.id):
        raise NotFound()
    return p


def create_project(db: Session, ctx: AccessContext, data: ProjectIn) -> Project:
    if not ctx.can("manage_projects"):  # company-level permission needed to create projects
        raise Forbidden()
    company = require_company(db)
    if db.execute(select(Project).where(Project.code == data.code)).scalar_one_or_none():
        raise Conflict("Project code already exists")
    p = Project(company_id=company.id, created_by=ctx.user_id, settings=ProjectSettings().model_dump(mode="json"),
                **data.model_dump())
    db.add(p)
    db.flush()
    audit(db, ctx, "project.created", "project", p.id, project_id=p.id, changes=data.model_dump())
    return p


def update_project(db: Session, ctx: AccessContext, project_id: uuid.UUID, data: ProjectUpdate) -> Project:
    p = get_project(db, ctx, project_id)
    ctx.require("manage_projects", project_id=p.id)
    changes = diff(p, data.model_dump(exclude_unset=True))
    audit(db, ctx, "project.updated", "project", p.id, project_id=p.id, changes=changes)
    return p


def update_project_settings(db: Session, ctx: AccessContext, project_id: uuid.UUID, data: dict[str, Any]) -> ProjectSettings:
    p = get_project(db, ctx, project_id)
    ctx.require("manage_settings", project_id=p.id)
    merged = load_settings(p.settings).model_dump(mode="json")
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k].update(v)
        else:
            merged[k] = v
    validated = ProjectSettings.model_validate(merged)
    p.settings = validated.model_dump(mode="json")
    audit(db, ctx, "project.settings_updated", "project", p.id, project_id=p.id, changes=data)
    return validated


def create_tower(db: Session, ctx: AccessContext, project_id: uuid.UUID, data: TowerIn) -> Tower:
    p = get_project(db, ctx, project_id)
    ctx.require("manage_projects", project_id=p.id)
    t = Tower(project_id=p.id, **data.model_dump())
    db.add(t)
    db.flush()
    audit(db, ctx, "tower.created", "tower", t.id, project_id=p.id, changes=data.model_dump())
    return t


def list_towers(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> list[Tower]:
    get_project(db, ctx, project_id)
    return list(db.execute(select(Tower).where(Tower.project_id == project_id).order_by(Tower.code)).scalars())


def create_common_area(db: Session, ctx: AccessContext, project_id: uuid.UUID, data: CommonAreaIn) -> CommonArea:
    p = get_project(db, ctx, project_id)
    ctx.require("manage_projects", project_id=p.id)
    _check_tower(db, p.id, data.tower_id)
    ca = CommonArea(project_id=p.id, **data.model_dump())
    db.add(ca)
    db.flush()
    audit(db, ctx, "common_area.created", "common_area", ca.id, project_id=p.id)
    return ca


def list_common_areas(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> list[CommonArea]:
    get_project(db, ctx, project_id)
    return list(db.execute(select(CommonArea).where(CommonArea.project_id == project_id).order_by(CommonArea.name)).scalars())


def create_parking_slot(db: Session, ctx: AccessContext, project_id: uuid.UUID, data: ParkingSlotIn) -> ParkingSlot:
    p = get_project(db, ctx, project_id)
    ctx.require("manage_projects", project_id=p.id)
    _check_tower(db, p.id, data.tower_id)
    if data.unit_id:
        u = db.get(Unit, data.unit_id)
        if u is None or u.project_id != p.id:
            raise ValidationFailed("Unit does not belong to this project")
    s = ParkingSlot(project_id=p.id, **data.model_dump())
    db.add(s)
    db.flush()
    audit(db, ctx, "parking_slot.created", "parking_slot", s.id, project_id=p.id)
    return s


def list_parking_slots(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> list[ParkingSlot]:
    get_project(db, ctx, project_id)
    return list(db.execute(select(ParkingSlot).where(ParkingSlot.project_id == project_id).order_by(ParkingSlot.code)).scalars())


def _check_tower(db: Session, project_id: uuid.UUID, tower_id: uuid.UUID | None) -> Tower | None:
    if tower_id is None:
        return None
    t = db.get(Tower, tower_id)
    if t is None or t.project_id != project_id:
        raise ValidationFailed("Tower does not belong to this project")
    return t


def create_unit_type(db: Session, ctx: AccessContext, data: UnitTypeIn) -> UnitType:
    ctx.require_anywhere("manage_units")
    ut = UnitType(**data.model_dump())
    db.add(ut)
    db.flush()
    return ut


def list_units(db: Session, ctx: AccessContext, *, project_id: uuid.UUID | None = None, tower_id: uuid.UUID | None = None,
               status: str | None = None, q: str | None = None):
    # residents can always list their own units, even without view_units
    stmt = select(Unit).where(or_(ctx.clause(Unit, "view_units"), Unit.id.in_(list(ctx.unit_ids))))
    if project_id:
        stmt = stmt.where(Unit.project_id == project_id)
    if tower_id:
        stmt = stmt.where(Unit.tower_id == tower_id)
    if status:
        stmt = stmt.where(Unit.status == status)
    if q:
        stmt = stmt.where(Unit.unit_number.ilike(f"%{q}%"))
    return stmt.order_by(Unit.unit_number)


def get_unit(db: Session, ctx: AccessContext, unit_id: uuid.UUID, perm: str = "view_units") -> Unit:
    u = db.get(Unit, unit_id)
    if u is None:
        raise NotFound()
    # residents can see their own unit even without view_units
    if not (ctx.can(perm, project_id=u.project_id, tower_id=u.tower_id, unit_id=u.id) or u.id in ctx.unit_ids):
        raise NotFound()
    return u


def create_unit(db: Session, ctx: AccessContext, data: UnitIn) -> Unit:
    ctx.require("manage_units", project_id=data.project_id)
    _check_tower(db, data.project_id, data.tower_id)
    if db.execute(select(Unit).where(Unit.project_id == data.project_id, Unit.unit_number == data.unit_number)).first():
        raise Conflict("Unit number already exists in this project")
    u = Unit(created_by=ctx.user_id, **data.model_dump())
    db.add(u)
    db.flush()
    audit(db, ctx, "unit.created", "unit", u.id, project_id=u.project_id, changes=data.model_dump())
    return u


def update_unit(db: Session, ctx: AccessContext, unit_id: uuid.UUID, data: UnitUpdate) -> Unit:
    u = get_scoped_or_404(db, ctx, Unit, unit_id, "view_units")
    ctx.require("manage_units", project_id=u.project_id, tower_id=u.tower_id, unit_id=u.id)
    changes = diff(u, data.model_dump(exclude_unset=True))
    u.updated_by = ctx.user_id
    audit(db, ctx, "unit.updated", "unit", u.id, project_id=u.project_id, changes=changes)
    return u


# ------------------------------------------------------------------ users & role assignments


def _assignable_check(db: Session, ctx: AccessContext, role: Role, scope_type: str, scope_id: uuid.UUID | None
                      ) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    """Resolve (scope_id, project_id) and prevent privilege escalation: the assigner must hold manage_roles (company
    scope) or manage_users over the target scope AND every permission of the role at that scope."""
    project_id: uuid.UUID | None = None
    tower_id: uuid.UUID | None = None
    unit_id: uuid.UUID | None = None
    if scope_type == "company":
        if scope_id is not None:
            raise ValidationFailed("Company scope takes no scope_id")
    elif scope_type == "project":
        p = db.get(Project, scope_id) if scope_id else None
        if p is None:
            raise ValidationFailed("Unknown project")
        project_id = p.id
    elif scope_type == "tower":
        t = db.get(Tower, scope_id) if scope_id else None
        if t is None:
            raise ValidationFailed("Unknown tower")
        project_id, tower_id = t.project_id, t.id
    elif scope_type == "unit":
        u = db.get(Unit, scope_id) if scope_id else None
        if u is None:
            raise ValidationFailed("Unknown unit")
        project_id, tower_id, unit_id = u.project_id, u.tower_id, u.id
    if scope_type == "company":
        if not ctx.can("manage_roles"):
            raise Forbidden("Company-wide roles can only be assigned by a company administrator")
        target = {}
    else:
        target = {"project_id": project_id}
        if not (ctx.can("manage_users", **target) or ctx.can("manage_roles", **target)):
            raise Forbidden()
    for perm in role.permission_keys:
        probe = {"project_id": project_id, "tower_id": tower_id, "unit_id": unit_id} if scope_type != "company" else {}
        if not (ctx.can(perm, **probe) or ctx.can(perm, project_id=project_id) or ctx.can(perm)):
            # Household-private and resident-only permissions are granted to residents by occupancy workflows, which
            # staff may perform without holding those permissions themselves.
            if role.default_scope_type == "unit" and scope_type == "unit" and ctx.can("manage_occupancy", project_id=project_id):
                continue
            raise Forbidden(f"You cannot grant a role that includes '{perm}'")
    return (scope_id if scope_type != "company" else None), project_id


def assign_role(db: Session, ctx: AccessContext | None, user: User, data: RoleAssignmentIn, *, source: str = "manual",
                source_id: uuid.UUID | None = None, skip_checks: bool = False) -> UserRoleAssignment:
    role = role_by_key(db, data.role_key)
    if skip_checks:
        scope_id = data.scope_id
        project_id = None
        if data.scope_type == "project":
            project_id = data.scope_id
        elif data.scope_type == "tower":
            project_id = db.get(Tower, data.scope_id).project_id  # type: ignore[union-attr]
        elif data.scope_type == "unit":
            project_id = db.get(Unit, data.scope_id).project_id  # type: ignore[union-attr]
    else:
        assert ctx is not None
        scope_id, project_id = _assignable_check(db, ctx, role, data.scope_type, data.scope_id)
    if data.permission_limit is not None:
        unknown = set(data.permission_limit) - set(PERMISSIONS)
        if unknown:
            raise ValidationFailed(f"Unknown permissions: {sorted(unknown)}")
    a = UserRoleAssignment(user_id=user.id, role_id=role.id, scope_type=data.scope_type, scope_id=scope_id,
                           project_id=project_id, permission_limit=data.permission_limit, source=source,
                           source_id=source_id, created_by=getattr(ctx, "user_id", None))
    db.add(a)
    db.flush()
    audit(db, ctx, "role.assigned", "user_role_assignment", a.id, project_id=project_id,
          changes={"user_id": user.id, "role": role.key, "scope_type": data.scope_type, "scope_id": scope_id,
                   "permission_limit": data.permission_limit})
    return a


def revoke_assignment(db: Session, ctx: AccessContext, assignment_id: uuid.UUID) -> None:
    a = db.get(UserRoleAssignment, assignment_id)
    if a is None or not a.is_active:
        raise NotFound()
    if a.scope_type == "company":
        if not ctx.can("manage_roles"):
            raise NotFound()
    elif not (ctx.can("manage_users", project_id=a.project_id) or ctx.can("manage_roles", project_id=a.project_id)):
        raise NotFound()
    if a.user_id == ctx.user_id and a.role.key == "super_admin":
        raise Conflict("You cannot remove your own super administrator role")
    a.is_active = False
    audit(db, ctx, "role.revoked", "user_role_assignment", a.id, project_id=a.project_id)


def grants_for_users(db: Session, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[UserRoleAssignment]]:
    out: dict[uuid.UUID, list[UserRoleAssignment]] = {u: [] for u in user_ids}
    if not user_ids:
        return out
    for a in db.execute(select(UserRoleAssignment).where(UserRoleAssignment.user_id.in_(user_ids),
                                                          UserRoleAssignment.is_active.is_(True))).scalars():
        out[a.user_id].append(a)
    return out


def list_users_stmt(db: Session, ctx: AccessContext, *, q: str | None = None, role_key: str | None = None,
                    project_id: uuid.UUID | None = None):
    if not (ctx.has_permission_anywhere("manage_users") or ctx.has_permission_anywhere("view_residents")):
        raise Forbidden()
    stmt = select(User)
    if not (ctx.can("manage_users") or ctx.can("view_residents")):
        pids = set()
        for perm in ("manage_users", "view_residents"):
            sf = ctx.scope_for(perm)
            pids |= sf.project_ids
        sub = select(UserRoleAssignment.user_id).where(UserRoleAssignment.project_id.in_(pids or {uuid.uuid4()}),
                                                        UserRoleAssignment.is_active.is_(True))
        stmt = stmt.where(User.id.in_(sub))
    if project_id:
        stmt = stmt.where(User.id.in_(select(UserRoleAssignment.user_id).where(
            UserRoleAssignment.project_id == project_id, UserRoleAssignment.is_active.is_(True))))
    if role_key:
        stmt = stmt.where(User.id.in_(select(UserRoleAssignment.user_id).join(Role).where(
            Role.key == role_key, UserRoleAssignment.is_active.is_(True))))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(User.full_name.ilike(like), User.email.ilike(like), User.phone.ilike(like)))
    return stmt.order_by(User.full_name)


def get_or_create_user(db: Session, *, full_name: str, email: str | None, phone: str | None) -> tuple[User, bool]:
    phone = normalize_phone(phone)  # stored the way sign-in looks it up
    email = email or None
    user = None
    if email:
        user = auth_service.find_user(db, email)
    if user is None and phone:
        user = auth_service.find_user(db, phone)
    if user:
        return user, False
    if not email and not phone:
        raise ValidationFailed("Email or phone is required")
    user = User(full_name=full_name, email=email, phone=phone)
    db.add(user)
    db.flush()
    return user, True


def create_user(db: Session, ctx: AccessContext, data: UserCreate) -> tuple[User, str | None]:
    ctx.require_anywhere("manage_users")
    if data.email and auth_service.find_user(db, data.email):
        raise Conflict("A user with this email already exists")
    if data.phone and auth_service.find_user(db, data.phone):
        raise Conflict("A user with this phone already exists")
    if not data.email and not data.phone:
        raise ValidationFailed("Email or phone is required")
    user = User(full_name=data.full_name, email=data.email, phone=data.phone,
                password_hash=hash_password(data.password) if data.password else None)
    db.add(user)
    db.flush()
    if data.role_key:
        if not data.scope_type:
            raise ValidationFailed("scope_type is required with role_key")
        a = assign_role(db, ctx, user, RoleAssignmentIn(role_key=data.role_key, scope_type=data.scope_type,
                                                       scope_id=data.scope_id))
        if data.staff_type and a.project_id:
            db.add(StaffProfile(user_id=user.id, project_id=a.project_id, staff_type=data.staff_type,
                                skills=data.skills, vendor_id=data.vendor_id,
                                service_provider_id=data.service_provider_id))
    link = auth_service.create_invite(db, user) if (data.send_invite and not data.password) else None
    audit(db, ctx, "user.created", "user", user.id, changes={"full_name": data.full_name, "role": data.role_key})
    return user, link


def get_user_scoped(db: Session, ctx: AccessContext, user_id: uuid.UUID) -> User:
    stmt = list_users_stmt(db, ctx).where(User.id == user_id)
    u = db.execute(stmt).scalar_one_or_none()
    if u is None:
        raise NotFound()
    return u


# ------------------------------------------------------------------ roles


def role_out(r: Role) -> dict[str, Any]:
    return {"id": r.id, "key": r.key, "name": r.name, "description": r.description, "is_system": r.is_system,
            "default_scope_type": r.default_scope_type, "shell": r.shell, "permissions": sorted(r.permission_keys)}


def create_role(db: Session, ctx: AccessContext, data: RoleIn) -> Role:
    if not ctx.can("manage_roles"):
        raise Forbidden()
    unknown = set(data.permissions) - set(PERMISSIONS)
    if unknown:
        raise ValidationFailed(f"Unknown permissions: {sorted(unknown)}")
    if db.execute(select(Role).where(Role.key == data.key)).first():
        raise Conflict("Role key already exists")
    r = Role(key=data.key, name=data.name, description=data.description, default_scope_type=data.default_scope_type,
             shell=data.shell, is_system=False)
    r.permissions = [RolePermission(permission_key=p) for p in sorted(set(data.permissions))]
    db.add(r)
    db.flush()
    audit(db, ctx, "role.created", "role", r.id, changes=data.model_dump())
    return r


def update_role(db: Session, ctx: AccessContext, role_id: uuid.UUID, data: RoleUpdate) -> Role:
    if not ctx.can("manage_roles"):
        raise Forbidden()
    r = db.get(Role, role_id)
    if r is None:
        raise NotFound()
    if data.permissions is not None:
        unknown = set(data.permissions) - set(PERMISSIONS)
        if unknown:
            raise ValidationFailed(f"Unknown permissions: {sorted(unknown)}")
        r.permissions = [RolePermission(permission_key=p) for p in sorted(set(data.permissions))]
    for f in ("name", "description", "shell"):
        v = getattr(data, f)
        if v is not None:
            setattr(r, f, v)
    audit(db, ctx, "role.updated", "role", r.id, changes=data.model_dump(exclude_unset=True))
    return r


# ------------------------------------------------------------------ vendors & staff


def _unique_vendor_name(db: Session, name: str, own_id: uuid.UUID | None = None) -> None:
    """Two entries with one name would be indistinguishable in the assign list."""
    stmt = select(Vendor.id).where(func.lower(func.trim(Vendor.name)) == name.strip().lower())
    if own_id is not None:
        stmt = stmt.where(Vendor.id != own_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise Conflict(f"{name.strip()} is already on the Team & vendors list")


def create_vendor(db: Session, ctx: AccessContext, data: VendorIn) -> Vendor:
    ctx.require_anywhere("manage_vendors")
    _unique_vendor_name(db, data.name)
    v = Vendor(created_by=ctx.user_id, **data.model_dump())
    db.add(v)
    db.flush()
    audit(db, ctx, "vendor.created", "vendor", v.id,
          changes={"name": v.name, "kind": "in-house staff" if v.is_individual else
                   "in-house team" if v.is_in_house else "vendor"})
    return v


def update_vendor(db: Session, ctx: AccessContext, vendor_id: uuid.UUID, data: VendorUpdate) -> Vendor:
    ctx.require_anywhere("manage_vendors")
    v = db.get(Vendor, vendor_id)
    if v is None:
        raise NotFound()
    if data.name is not None:
        _unique_vendor_name(db, data.name, v.id)
    changes = diff(v, data.model_dump(exclude_unset=True))
    audit(db, ctx, "vendor.updated", "vendor", v.id, changes=changes)
    return v


def list_vendors(db: Session, ctx: AccessContext, active_only: bool = False) -> list[Vendor]:
    if not any(ctx.has_permission_anywhere(p) for p in ("manage_vendors", "assign_work_order", "manage_pm_schedules",
                                                        "view_assets", "manage_concierge_catalog")):
        raise Forbidden()
    stmt = select(Vendor).order_by(Vendor.name)
    if active_only:
        stmt = stmt.where(Vendor.is_active.is_(True))
    return list(db.execute(stmt).scalars())


def list_staff(db: Session, ctx: AccessContext, project_id: uuid.UUID | None, staff_type: str | None = None):
    if not (ctx.has_permission_anywhere("assign_work_order") or ctx.has_permission_anywhere("manage_users")):
        raise Forbidden()
    pids = ctx.project_ids_for("assign_work_order")
    pids_users = ctx.project_ids_for("manage_users")
    stmt = select(StaffProfile, User).join(User, User.id == StaffProfile.user_id).where(StaffProfile.is_active.is_(True))
    if pids is not None and pids_users is not None:
        allowed = (pids or set()) | (pids_users or set())
        stmt = stmt.where(StaffProfile.project_id.in_(allowed or {uuid.uuid4()}))
    if project_id:
        stmt = stmt.where(StaffProfile.project_id == project_id)
    if staff_type:
        stmt = stmt.where(StaffProfile.staff_type == staff_type)
    return db.execute(stmt.order_by(User.full_name)).all()


def counts_for_projects(db: Session, project_ids: list[uuid.UUID]) -> tuple[dict, dict]:
    units = dict(db.execute(select(Unit.project_id, func.count()).where(Unit.project_id.in_(project_ids))
                            .group_by(Unit.project_id)).all())
    towers = dict(db.execute(select(Tower.project_id, func.count()).where(Tower.project_id.in_(project_ids))
                             .group_by(Tower.project_id)).all())
    return units, towers
