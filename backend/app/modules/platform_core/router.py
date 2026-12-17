"""HTTP routes for platform core (auth, company, hierarchy, users, roles, occupancy, system)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from fastapi.responses import Response as RawResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.deps import get_ctx, get_current_user
from app.core.errors import Forbidden, NotFound, Unauthenticated
from app.core.scope import AccessContext
from app.core.utils import PageParams, paginate
from app.modules.platform_core import auth_service, service, system_service
from app.modules.platform_core import occupancy_service as occ
from app.modules.platform_core.models import (
    AuditLog,
    MoveEvent,
    Project,
    Role,
    Tenancy,
    Unit,
    UnitType,
    User,
)
from app.modules.platform_core.project_settings import load_settings
from app.modules.platform_core.schemas import (
    ApprovalDecisionIn,
    AttachmentOut,
    AuditOut,
    CommonAreaIn,
    CommonAreaOut,
    CompanyOut,
    CompanyUpdate,
    ConsentIn,
    DataRequestIn,
    DataRequestOut,
    GrantOut,
    HouseholdMemberIn,
    HouseholdMemberOut,
    HouseholdMemberUpdate,
    HouseholdOut,
    HouseholdUpdate,
    InvitationAcceptIn,
    LoginIn,
    MeOut,
    MoveEventIn,
    MoveEventOut,
    NotificationOut,
    NotificationPrefsIn,
    OccupancyOut,
    OtpRequestIn,
    OtpVerifyIn,
    OwnershipIn,
    OwnershipOut,
    ParkingSlotIn,
    ParkingSlotOut,
    PasswordChangeIn,
    PasswordForgotIn,
    PasswordResetIn,
    PermissionOut,
    ProjectIn,
    ProjectOut,
    ProjectUpdate,
    RoleAssignmentIn,
    RoleIn,
    RoleUpdate,
    SetupIn,
    SignedUrlOut,
    StaffOut,
    TenancyIn,
    TenancyOut,
    TokenOut,
    TowerIn,
    TowerOut,
    UnitIn,
    UnitOut,
    UnitTypeIn,
    UnitTypeOut,
    UnitUpdate,
    UserCreate,
    UserCreatedOut,
    UserOut,
    UserUpdate,
    VendorIn,
    VendorOut,
    VendorUpdate,
)

REFRESH_COOKIE = "above_refresh"

auth_router = APIRouter(prefix="/auth", tags=["auth"])
core_router = APIRouter(tags=["core"])
system_router = APIRouter(tags=["system"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_refresh_cookie(response: Response, raw: str) -> None:
    s = get_settings()
    response.set_cookie(REFRESH_COOKIE, raw, httponly=True, secure=s.cookie_secure, samesite="strict",
                        max_age=s.refresh_token_days * 86400, path=f"{s.api_prefix}/auth")


def _require_csrf_header(request: Request) -> None:
    if request.headers.get("X-Requested-With") != "above-web":
        raise Forbidden("Missing X-Requested-With header")


def _token_out(access: str) -> TokenOut:
    return TokenOut(access_token=access, expires_in=get_settings().access_token_minutes * 60)


# ===================================================================================================== auth
@auth_router.post("/login", response_model=TokenOut)
def login(data: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    _, access, raw = auth_service.login(db, data.identifier, data.password, _client_ip(request))
    _set_refresh_cookie(response, raw)
    return _token_out(access)


@auth_router.post("/refresh", response_model=TokenOut)
def refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    _require_csrf_header(request)
    try:
        _, access, raw = auth_service.refresh(db, request.cookies.get(REFRESH_COOKIE))
    except Unauthenticated:
        db.commit()  # persist family revocation on reuse detection
        response.delete_cookie(REFRESH_COOKIE, path=f"{get_settings().api_prefix}/auth")
        raise
    _set_refresh_cookie(response, raw)
    return _token_out(access)


@auth_router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    _require_csrf_header(request)
    auth_service.logout(db, request.cookies.get(REFRESH_COOKIE))
    response.delete_cookie(REFRESH_COOKIE, path=f"{get_settings().api_prefix}/auth")
    response.status_code = 204
    return response


@auth_router.get("/me", response_model=MeOut)
def me(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.me_payload(db, ctx)


@auth_router.post("/otp/request", status_code=202)
def otp_request(data: OtpRequestIn, request: Request, db: Session = Depends(get_db)):
    auth_service.request_otp(db, data.phone, _client_ip(request))
    return {"status": "sent_if_registered"}


@auth_router.post("/otp/verify", response_model=TokenOut)
def otp_verify(data: OtpVerifyIn, response: Response, db: Session = Depends(get_db)):
    _, access, raw = auth_service.verify_otp(db, data.phone, data.code)
    _set_refresh_cookie(response, raw)
    return _token_out(access)


@auth_router.post("/password/forgot", status_code=202)
def password_forgot(data: PasswordForgotIn, request: Request, db: Session = Depends(get_db)):
    auth_service.forgot_password(db, data.email, _client_ip(request))
    return {"status": "sent_if_registered"}


@auth_router.post("/password/reset", status_code=204)
def password_reset(data: PasswordResetIn, db: Session = Depends(get_db)):
    auth_service.reset_password(db, data.token, data.new_password)
    return Response(status_code=204)


@auth_router.post("/password/change", status_code=204)
def password_change(data: PasswordChangeIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    auth_service.change_password(db, db.merge(user), data.current_password, data.new_password)
    return Response(status_code=204)


@auth_router.post("/invitations/accept", status_code=204)
def invitation_accept(data: InvitationAcceptIn, db: Session = Depends(get_db)):
    auth_service.accept_invite(db, data.token, data.password)
    return Response(status_code=204)


# ===================================================================================================== company
@system_router.get("/meta")
def meta(db: Session = Depends(get_db)):
    """Public: branding and environment flags for the login screen."""
    c = service.get_company(db)
    s = get_settings()
    return {
        "setup_required": c is None,
        "company": {"name": c.name, "brand_primary": c.brand_primary, "brand_accent": c.brand_accent,
                    "logo_attachment_id": c.logo_attachment_id, "currency": c.currency, "locale": c.locale,
                    "timezone": c.timezone} if c else None,
        "demo_mode": s.demo_mode,
        "payment_sandbox": s.payment_provider == "mock",
        "ai_provider": s.effective_ai_provider,
        "environment": s.environment,
    }


@system_router.post("/setup/initialize", response_model=CompanyOut, status_code=201)
def setup(data: SetupIn, db: Session = Depends(get_db)):
    company, _ = service.setup_initialize(db, data)
    return company


@core_router.get("/company", response_model=CompanyOut)
def get_company(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.require_company(db)


@core_router.patch("/company", response_model=CompanyOut)
def patch_company(data: CompanyUpdate, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.update_company(db, ctx, data)


# ===================================================================================================== projects
def _project_out(p: Project, units: dict, towers: dict) -> ProjectOut:
    out = ProjectOut.model_validate(p)
    out.units_count = units.get(p.id, 0)
    out.towers_count = towers.get(p.id, 0)
    return out


@core_router.get("/projects", response_model=list[ProjectOut])
def list_projects(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    projects = service.list_projects(db, ctx)
    units, towers = service.counts_for_projects(db, [p.id for p in projects])
    return [_project_out(p, units, towers) for p in projects]


@core_router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(data: ProjectIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_project(db, ctx, data)


@core_router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    p = service.get_project(db, ctx, project_id)
    units, towers = service.counts_for_projects(db, [p.id])
    return _project_out(p, units, towers)


@core_router.patch("/projects/{project_id}", response_model=ProjectOut)
def patch_project(project_id: uuid.UUID, data: ProjectUpdate, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    return service.update_project(db, ctx, project_id, data)


@core_router.get("/projects/{project_id}/settings")
def get_project_settings(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    p = service.get_project(db, ctx, project_id)
    ctx.require("manage_settings", project_id=p.id, visible_perm="view_projects")
    return load_settings(p.settings).model_dump(mode="json")


@core_router.patch("/projects/{project_id}/settings")
def patch_project_settings(project_id: uuid.UUID, data: dict[str, Any], ctx: AccessContext = Depends(get_ctx),
                           db: Session = Depends(get_db)):
    return service.update_project_settings(db, ctx, project_id, data).model_dump(mode="json")


@core_router.get("/projects/{project_id}/towers", response_model=list[TowerOut])
def list_towers(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_towers(db, ctx, project_id)


@core_router.post("/projects/{project_id}/towers", response_model=TowerOut, status_code=201)
def create_tower(project_id: uuid.UUID, data: TowerIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_tower(db, ctx, project_id, data)


@core_router.get("/projects/{project_id}/common-areas", response_model=list[CommonAreaOut])
def list_common_areas(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_common_areas(db, ctx, project_id)


@core_router.post("/projects/{project_id}/common-areas", response_model=CommonAreaOut, status_code=201)
def create_common_area(project_id: uuid.UUID, data: CommonAreaIn, ctx: AccessContext = Depends(get_ctx),
                       db: Session = Depends(get_db)):
    return service.create_common_area(db, ctx, project_id, data)


@core_router.get("/projects/{project_id}/parking-slots", response_model=list[ParkingSlotOut])
def list_parking(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_parking_slots(db, ctx, project_id)


@core_router.post("/projects/{project_id}/parking-slots", response_model=ParkingSlotOut, status_code=201)
def create_parking(project_id: uuid.UUID, data: ParkingSlotIn, ctx: AccessContext = Depends(get_ctx),
                   db: Session = Depends(get_db)):
    return service.create_parking_slot(db, ctx, project_id, data)


# ===================================================================================================== units
@core_router.get("/unit-types", response_model=list[UnitTypeOut])
def list_unit_types(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return list(db.execute(select(UnitType).order_by(UnitType.name)).scalars())


@core_router.post("/unit-types", response_model=UnitTypeOut, status_code=201)
def create_unit_type(data: UnitTypeIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_unit_type(db, ctx, data)


def _unit_out(u: Unit) -> UnitOut:
    out = UnitOut.model_validate(u)
    out.tower_name = u.tower.name if u.tower else None
    out.unit_type_name = u.unit_type.name if u.unit_type else None
    return out


@core_router.get("/units")
def list_units(project_id: uuid.UUID | None = None, tower_id: uuid.UUID | None = None, status: str | None = None,
               q: str | None = None, page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    stmt = service.list_units(db, ctx, project_id=project_id, tower_id=tower_id, status=status, q=q)
    return paginate(db, stmt, page, _unit_out)


@core_router.post("/units", response_model=UnitOut, status_code=201)
def create_unit(data: UnitIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _unit_out(service.create_unit(db, ctx, data))


@core_router.get("/units/{unit_id}", response_model=UnitOut)
def get_unit(unit_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _unit_out(service.get_unit(db, ctx, unit_id))


@core_router.patch("/units/{unit_id}", response_model=UnitOut)
def patch_unit(unit_id: uuid.UUID, data: UnitUpdate, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return _unit_out(service.update_unit(db, ctx, unit_id, data))


@core_router.get("/units/{unit_id}/occupancy", response_model=OccupancyOut)
def unit_occupancy(unit_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.occupancy_payload(db, ctx, unit_id)


@core_router.post("/units/{unit_id}/ownerships", status_code=201)
def add_ownership(unit_id: uuid.UUID, data: OwnershipIn, ctx: AccessContext = Depends(get_ctx),
                  db: Session = Depends(get_db)):
    own, link = occ.add_ownership(db, ctx, unit_id, data)
    out = OwnershipOut.model_validate(own).model_dump(mode="json")
    out["invite_link"] = link
    return out


@core_router.post("/ownerships/{ownership_id}/end", response_model=OwnershipOut)
def end_ownership(ownership_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return occ.end_ownership(db, ctx, ownership_id)


@core_router.get("/tenancies", response_model=list[TenancyOut])
def list_tenancies(project_id: uuid.UUID | None = None, status: str | None = None,
                   ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = ctx.apply(select(Tenancy), Tenancy, "view_residents")
    if project_id:
        stmt = stmt.where(Tenancy.project_id == project_id)
    if status:
        stmt = stmt.where(Tenancy.status == status)
    rows = db.execute(stmt.order_by(Tenancy.created_at.desc()).limit(500)).scalars().all()
    return [TenancyOut.model_validate(t).model_copy(update={"tenant_name": t.tenant.full_name}) for t in rows]


@core_router.post("/tenancies", status_code=201)
def create_tenancy(data: TenancyIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    t, link = occ.create_tenancy(db, ctx, data)
    out = TenancyOut.model_validate(t).model_copy(update={"tenant_name": t.tenant.full_name}).model_dump(mode="json")
    out["invite_link"] = link
    return out


@core_router.get("/projects/{project_id}/residents")
def project_residents(project_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    """Every flat in the project with its owners, tenant, household size and how many have not signed in yet."""
    return system_service.residents_overview(db, ctx, project_id)


@core_router.post("/users/{user_id}/invite")
def resend_invite(user_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return {"invite_link": occ.resend_invite(db, ctx, user_id)}


@core_router.post("/tenancies/{tenancy_id}/end", response_model=TenancyOut)
def end_tenancy(tenancy_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return occ.end_tenancy(db, ctx, tenancy_id)


@core_router.get("/move-events", response_model=list[MoveEventOut])
def list_move_events(project_id: uuid.UUID | None = None, status: str | None = None,
                     ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = ctx.apply(select(MoveEvent), MoveEvent, "manage_occupancy")
    if project_id:
        stmt = stmt.where(MoveEvent.project_id == project_id)
    if status:
        stmt = stmt.where(MoveEvent.status == status)
    return db.execute(stmt.order_by(MoveEvent.scheduled_date.desc()).limit(500)).scalars().all()


@core_router.post("/move-events", response_model=MoveEventOut, status_code=201)
def create_move_event(data: MoveEventIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return occ.create_move_event(db, ctx, data)


@core_router.post("/move-events/{event_id}/complete", response_model=MoveEventOut)
def complete_move_event(event_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return occ.complete_move_event(db, ctx, event_id)


# ===================================================================================================== households
@core_router.get("/households/mine", response_model=list[HouseholdOut])
def my_households(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    out = []
    for unit_id in sorted(ctx.unit_ids_for("view_household"), key=str):
        hh = occ.active_household(db, unit_id)
        if hh:
            out.append(system_service.household_payload(db, ctx, hh))
    return out


@core_router.get("/households/{household_id}", response_model=HouseholdOut)
def get_household(household_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.household_payload(db, ctx, occ.get_household(db, ctx, household_id))


@core_router.patch("/households/{household_id}", response_model=HouseholdOut)
def patch_household(household_id: uuid.UUID, data: HouseholdUpdate, ctx: AccessContext = Depends(get_ctx),
                    db: Session = Depends(get_db)):
    return system_service.household_payload(db, ctx, occ.update_household(db, ctx, household_id, data))


@core_router.get("/households/{household_id}/members", response_model=list[HouseholdMemberOut])
def list_members(household_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.household_payload(db, ctx, occ.get_household(db, ctx, household_id))["members"]


@core_router.post("/households/{household_id}/members", status_code=201)
def add_member(household_id: uuid.UUID, data: HouseholdMemberIn, ctx: AccessContext = Depends(get_ctx),
               db: Session = Depends(get_db)):
    m, link = occ.add_member(db, ctx, household_id, data)
    out = system_service.member_out(m, ctx, unmask=True)
    out["invite_link"] = link
    return out


@core_router.patch("/household-members/{member_id}", response_model=HouseholdMemberOut)
def patch_member(member_id: uuid.UUID, data: HouseholdMemberUpdate, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    return system_service.member_out(occ.update_member(db, ctx, member_id, data), ctx, unmask=True)


@core_router.delete("/household-members/{member_id}", status_code=204)
def delete_member(member_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    occ.remove_member(db, ctx, member_id)
    return RawResponse(status_code=204)


# ===================================================================================================== users & roles
def _grant_out(a) -> GrantOut:
    return GrantOut(assignment_id=a.id, role_key=a.role.key, role_name=a.role.name, shell=a.role.shell,
                    scope_type=a.scope_type, scope_id=a.scope_id, project_id=a.project_id)


@core_router.get("/users")
def list_users(q: str | None = None, role_key: str | None = None, project_id: uuid.UUID | None = None,
               page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    stmt = service.list_users_stmt(db, ctx, q=q, role_key=role_key, project_id=project_id)
    result = paginate(db, stmt, page)
    grants = service.grants_for_users(db, [u.id for u in result["items"]])
    result["items"] = [system_service.user_out(u, grants.get(u.id, []), ctx) for u in result["items"]]
    return result


@core_router.post("/users", response_model=UserCreatedOut, status_code=201)
def create_user(data: UserCreate, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    user, link = service.create_user(db, ctx, data)
    grants = service.grants_for_users(db, [user.id])
    out = system_service.user_out(user, grants[user.id], ctx, unmask=True)
    out["invite_link"] = link
    return out


@core_router.get("/users/{user_id}", response_model=UserOut)
def get_user(user_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    user = service.get_user_scoped(db, ctx, user_id)
    return system_service.user_out(user, service.grants_for_users(db, [user.id])[user.id], ctx)


@core_router.patch("/users/{user_id}", response_model=UserOut)
def patch_user(user_id: uuid.UUID, data: UserUpdate, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    user = service.get_user_scoped(db, ctx, user_id)
    ctx.require_anywhere("manage_users")
    return system_service.update_user(db, ctx, user, data)


@core_router.post("/users/{user_id}/role-assignments", response_model=GrantOut, status_code=201)
def add_role_assignment(user_id: uuid.UUID, data: RoleAssignmentIn, ctx: AccessContext = Depends(get_ctx),
                        db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        raise NotFound()
    return _grant_out(service.assign_role(db, ctx, user, data))


@core_router.delete("/role-assignments/{assignment_id}", status_code=204)
def delete_role_assignment(assignment_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    service.revoke_assignment(db, ctx, assignment_id)
    return RawResponse(status_code=204)


@core_router.get("/roles")
def list_roles(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    if not (ctx.has_permission_anywhere("manage_users") or ctx.has_permission_anywhere("manage_roles")):
        raise Forbidden()
    return [service.role_out(r) for r in db.execute(select(Role).order_by(Role.name)).scalars()]


@core_router.post("/roles", status_code=201)
def create_role(data: RoleIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.role_out(service.create_role(db, ctx, data))


@core_router.patch("/roles/{role_id}")
def patch_role(role_id: uuid.UUID, data: RoleUpdate, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.role_out(service.update_role(db, ctx, role_id, data))


@core_router.get("/permissions", response_model=list[PermissionOut])
def list_permissions(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    from app.modules.platform_core.models import Permission

    return list(db.execute(select(Permission).order_by(Permission.group, Permission.key)).scalars())


@core_router.get("/vendors", response_model=list[VendorOut])
def list_vendors(active_only: bool = False, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.list_vendors(db, ctx, active_only)


@core_router.post("/vendors", response_model=VendorOut, status_code=201)
def create_vendor(data: VendorIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return service.create_vendor(db, ctx, data)


@core_router.patch("/vendors/{vendor_id}", response_model=VendorOut)
def patch_vendor(vendor_id: uuid.UUID, data: VendorUpdate, ctx: AccessContext = Depends(get_ctx),
                 db: Session = Depends(get_db)):
    return service.update_vendor(db, ctx, vendor_id, data)


@core_router.get("/staff", response_model=list[StaffOut])
def list_staff(project_id: uuid.UUID | None = None, staff_type: str | None = None,
               ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.staff_payload(db, service.list_staff(db, ctx, project_id, staff_type))


# ===================================================================================================== system
@system_router.get("/audit-logs")
def audit_logs(entity_type: str | None = None, entity_id: str | None = None, project_id: uuid.UUID | None = None,
               page: PageParams = Depends(), ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    ctx.require_anywhere("view_audit_logs")
    stmt = select(AuditLog).order_by(AuditLog.id.desc())
    pids = ctx.project_ids_for("view_audit_logs")
    if pids is not None:
        stmt = stmt.where(AuditLog.project_id.in_(pids or {uuid.uuid4()}))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if project_id:
        stmt = stmt.where(AuditLog.project_id == project_id)
    return paginate(db, stmt, page, lambda a: AuditOut.model_validate(a))


@system_router.post("/attachments", response_model=AttachmentOut, status_code=201)
async def upload_attachment(file: UploadFile = File(...), purpose: str = Form("general"),
                            unit_id: uuid.UUID | None = Form(None), project_id: uuid.UUID | None = Form(None),
                            ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    data = await file.read()
    return system_service.store_attachment(db, ctx, data=data, filename=file.filename or "upload",
                                           content_type=file.content_type or "application/octet-stream",
                                           purpose=purpose, unit_id=unit_id, project_id=project_id)


@system_router.get("/attachments/{attachment_id}", response_model=SignedUrlOut)
def attachment_url(attachment_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.attachment_signed_url(db, ctx, attachment_id)


@system_router.get("/files/{token}")
def download_file(token: str, db: Session = Depends(get_db)):
    return system_service.serve_local_file(db, token)


@system_router.get("/notifications")
def list_notifications(unread_only: bool = False, page: PageParams = Depends(), user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    from app.modules.notifications.models import Notification

    stmt = select(Notification).where(Notification.user_id == user.id).order_by(Notification.created_at.desc())
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    result = paginate(db, stmt, page, lambda n: NotificationOut.model_validate(n))
    result["unread"] = system_service.unread_count(db, user.id)
    return result


@system_router.post("/notifications/{notification_id}/read", status_code=204)
def read_notification(notification_id: uuid.UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    system_service.mark_read(db, user.id, notification_id)
    return RawResponse(status_code=204)


@system_router.post("/notifications/read-all", status_code=204)
def read_all(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    system_service.mark_read(db, user.id, None)
    return RawResponse(status_code=204)


@system_router.get("/notifications/preferences")
def get_prefs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return system_service.get_prefs(db, user.id)


@system_router.put("/notifications/preferences")
def put_prefs(data: NotificationPrefsIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return system_service.set_prefs(db, user.id, data)


@system_router.get("/approvals")
def list_approvals(status: str | None = "pending", project_id: uuid.UUID | None = None, page: PageParams = Depends(),
                   ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.list_approvals(db, ctx, status=status, project_id=project_id, page=page)


@system_router.get("/approvals/{approval_id}")
def get_approval(approval_id: uuid.UUID, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.get_approval(db, ctx, approval_id)


@system_router.post("/approvals/{approval_id}/approve")
def approve(approval_id: uuid.UUID, data: ApprovalDecisionIn, ctx: AccessContext = Depends(get_ctx),
            db: Session = Depends(get_db)):
    return system_service.decide_approval(db, ctx, approval_id, True, data)


@system_router.post("/approvals/{approval_id}/reject")
def reject(approval_id: uuid.UUID, data: ApprovalDecisionIn, ctx: AccessContext = Depends(get_ctx),
           db: Session = Depends(get_db)):
    return system_service.decide_approval(db, ctx, approval_id, False, data)


@system_router.get("/privacy/requests", response_model=list[DataRequestOut])
def list_privacy_requests(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.list_data_requests(db, ctx)


@system_router.post("/privacy/requests", response_model=DataRequestOut, status_code=201)
def create_privacy_request(data: DataRequestIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.create_data_request(db, ctx, data)


@system_router.get("/privacy/export")
def privacy_export(ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.export_my_data(db, ctx)


@system_router.get("/privacy/consents")
def get_consents(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return system_service.get_consents(db, user.id)


@system_router.put("/privacy/consents")
def put_consent(data: ConsentIn, ctx: AccessContext = Depends(get_ctx), db: Session = Depends(get_db)):
    return system_service.set_consent(db, ctx, data)
