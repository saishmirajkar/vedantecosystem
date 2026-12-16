"""Synthetic test world: two projects, towers, units and a user in every role."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.core.scope import build_access_context
from app.core.security import create_access_token, hash_password
from app.modules.platform_core import occupancy_service as occ
from app.modules.platform_core import service
from app.modules.platform_core.models import (
    Company,
    Project,
    StaffProfile,
    Tower,
    Unit,
    User,
    UserRoleAssignment,
)
from app.modules.platform_core.project_settings import ProjectSettings
from app.modules.platform_core.schemas import OwnershipIn, RoleAssignmentIn
from app.modules.platform_core.service import ensure_in_house_team

PASSWORD = "Password123!"
_PW_HASH: str | None = None


def _pw() -> str:
    global _PW_HASH
    if _PW_HASH is None:
        _PW_HASH = hash_password(PASSWORD)
    return _PW_HASH


def make_user(db: Session, name: str, email: str, phone: str | None = None) -> User:
    u = User(full_name=name, email=email, phone=phone, password_hash=_pw())
    db.add(u)
    db.flush()
    return u


def grant(db: Session, user: User, role: str, scope_type: str, scope_id=None) -> None:
    service.assign_role(db, None, user, RoleAssignmentIn(role_key=role, scope_type=scope_type, scope_id=scope_id),
                        skip_checks=True)


#: A client-defined desk role (this edition ships no helpdesk role): ticket triage without approval authority.
#: Used to test tower scoping and work-order approval thresholds for a user below the facility manager.
TOWER_DESK_PERMISSIONS = ("view_projects", "view_units", "view_residents", "view_tickets", "create_ticket",
                          "manage_tickets", "assign_work_order", "view_community")


def tower_desk_role(db: Session) -> None:
    from app.modules.platform_core.models import Role, RolePermission

    role = Role(key="tower_desk", name="Tower desk (custom)", description="Test-only custom role", is_system=False,
                default_scope_type="tower", shell="manager")
    role.permissions = [RolePermission(permission_key=p) for p in TOWER_DESK_PERMISSIONS]
    db.add(role)
    db.flush()


#: A client-defined field role (this edition ships no technician role: jobs go to the in-house team or a vendor and
#: the manager records them). Clients can still create one through the roles API; it keeps the visit-code and
#: after-photo checks covered for people who work their own jobs.
FIELD_STAFF_PERMISSIONS = ("view_projects", "view_tickets", "update_work_order", "view_assets", "manage_inspections",
                           "record_meter_readings", "view_community", "report_incident")


def field_staff_role(db: Session) -> None:
    from app.modules.platform_core.models import Role, RolePermission

    role = Role(key="field_staff", name="Field staff (custom)", description="Test-only custom role", is_system=False,
                default_scope_type="project", shell="technician")
    role.permissions = [RolePermission(permission_key=p) for p in FIELD_STAFF_PERMISSIONS]
    db.add(role)
    db.flush()


def ctx_for(db: Session, user: User):
    return build_access_context(db, user)


def headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def build_world(db: Session) -> SimpleNamespace:
    service.sync_rbac(db)
    company = Company(name="Test Developer", currency="INR", timezone="Asia/Kolkata", setup_completed=True)
    db.add(company)
    db.flush()
    w = SimpleNamespace(company=company)

    def project(code: str, name: str) -> Project:
        p = Project(company_id=company.id, code=code, name=name, settings=ProjectSettings().model_dump(mode="json"),
                    dlp_start=date(2025, 1, 1), dlp_end=date(2030, 12, 31), handover_date=date(2025, 1, 1))
        db.add(p)
        db.flush()
        return p

    w.pa = project("ALPHA", "Alpha Residency")
    w.pb = project("BETA", "Beta Heights")
    w.ta = Tower(project_id=w.pa.id, name="Tower A", code="A")
    w.tb = Tower(project_id=w.pa.id, name="Tower B", code="B")
    w.tx = Tower(project_id=w.pb.id, name="Tower X", code="X")
    db.add_all([w.ta, w.tb, w.tx])
    db.flush()

    def unit(p: Project, t: Tower, number: str, area: str = "1000") -> Unit:
        u = Unit(project_id=p.id, tower_id=t.id, unit_number=number, carpet_area=Decimal(area),
                 super_area=Decimal(area) * Decimal("1.3"), floor=1)
        db.add(u)
        db.flush()
        return u

    w.ua1 = unit(w.pa, w.ta, "A-101", "1000")
    w.ua2 = unit(w.pa, w.ta, "A-102", "1200")
    w.ub1 = unit(w.pa, w.tb, "B-101", "900")
    w.ux1 = unit(w.pb, w.tx, "X-101", "1100")

    w.admin = make_user(db, "Super Admin", "admin@example.com")
    grant(db, w.admin, "super_admin", "company")
    w.owner = make_user(db, "Olivia Owner", "owner@example.com")
    grant(db, w.owner, "owner", "company")
    w.mgr_a = make_user(db, "Manny Alpha", "mgr.a@example.com", "+919000000001")
    grant(db, w.mgr_a, "facility_manager", "project", w.pa.id)
    w.mgr_b = make_user(db, "Mandy Beta", "mgr.b@example.com", "+919000000002")
    grant(db, w.mgr_b, "facility_manager", "project", w.pb.id)
    tower_desk_role(db)
    w.helpdesk_tb = make_user(db, "Tower B Desk", "desk.tb@example.com")
    grant(db, w.helpdesk_tb, "tower_desk", "tower", w.tb.id)
    w.team = ensure_in_house_team(db)
    field_staff_role(db)
    w.tech = make_user(db, "Tara Tech", "tech@example.com", "+919000000003")
    grant(db, w.tech, "field_staff", "project", w.pa.id)
    db.add(StaffProfile(user_id=w.tech.id, project_id=w.pa.id, staff_type="technician", skills=["plumbing"]))
    w.tech2 = make_user(db, "Tom Tech", "tech2@example.com")
    grant(db, w.tech2, "field_staff", "project", w.pa.id)
    db.add(StaffProfile(user_id=w.tech2.id, project_id=w.pa.id, staff_type="technician", skills=["electrical"]))
    w.guard = make_user(db, "Gary Guard", "guard@example.com")
    grant(db, w.guard, "security", "project", w.pa.id)
    w.desk = make_user(db, "Cody Concierge", "desk@example.com")
    grant(db, w.desk, "concierge_staff", "project", w.pa.id)

    admin_ctx = ctx_for(db, w.admin)
    w.admin_ctx = admin_ctx

    def resident(u: Unit, name: str, email: str, phone: str) -> User:
        own, _ = occ.add_ownership(db, admin_ctx, u.id, OwnershipIn(full_name=name, email=email, phone=phone,
                                                                    from_date=date(2025, 1, 1), send_invite=False))
        user = db.get(User, own.user_id)
        user.password_hash = _pw()
        return user

    w.res_a1 = resident(w.ua1, "Rita Resident", "rita@example.com", "+919111111111")
    w.res_a2 = resident(w.ua2, "Ravi Resident", "ravi@example.com", "+919222222222")
    w.res_b1 = resident(w.ub1, "Bina Resident", "bina@example.com", "+919333333333")
    w.res_x1 = resident(w.ux1, "Xavier Resident", "xavier@example.com", "+919444444444")
    db.flush()
    return w


def active_roles(db: Session, user: User) -> list[str]:
    from sqlalchemy import select

    return [a.role.key for a in db.execute(select(UserRoleAssignment).where(
        UserRoleAssignment.user_id == user.id, UserRoleAssignment.is_active.is_(True))).scalars()]
