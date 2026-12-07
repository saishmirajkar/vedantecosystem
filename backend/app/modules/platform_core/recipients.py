"""Find users who hold a permission over a target (used to route notifications and approvals)."""

from __future__ import annotations

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.modules.platform_core.models import Role, RolePermission, Unit, UserRoleAssignment


def users_with_permission(db: Session, perm: str, *, project_id: uuid.UUID | None, unit_id: uuid.UUID | None = None,
                          include_company: bool = True, exclude_company: bool = False) -> list[uuid.UUID]:
    """Users whose active grant covers `perm` on the target. With `unit_id`, only unit/tower/project-scoped grants
    that cover that unit (and company grants unless excluded)."""
    tower_id = None
    if unit_id:
        tower_id = db.execute(select(Unit.tower_id).where(Unit.id == unit_id)).scalar_one_or_none()
    conds = []
    if include_company and not exclude_company:
        conds.append(UserRoleAssignment.scope_type == "company")
    if project_id:
        conds.append((UserRoleAssignment.scope_type == "project") & (UserRoleAssignment.project_id == project_id))
    if tower_id:
        conds.append((UserRoleAssignment.scope_type == "tower") & (UserRoleAssignment.scope_id == tower_id))
    if unit_id:
        conds.append((UserRoleAssignment.scope_type == "unit") & (UserRoleAssignment.scope_id == unit_id))
    if not conds:
        return []
    stmt = (
        select(UserRoleAssignment.user_id, UserRoleAssignment.permission_limit)
        .join(Role, Role.id == UserRoleAssignment.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(UserRoleAssignment.is_active.is_(True), RolePermission.permission_key == perm, or_(*conds))
    )
    out: list[uuid.UUID] = []
    for uid, limit in db.execute(stmt):
        if limit is not None and perm not in limit:
            continue
        if uid not in out:
            out.append(uid)
    return out


def unit_residents(db: Session, unit_id: uuid.UUID, perm: str = "view_household") -> list[uuid.UUID]:
    """Residents of a unit (unit-scoped grants only: owners, tenants, household members) holding `perm`."""
    stmt = (
        select(UserRoleAssignment.user_id, UserRoleAssignment.permission_limit)
        .join(Role, Role.id == UserRoleAssignment.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .where(UserRoleAssignment.is_active.is_(True), UserRoleAssignment.scope_type == "unit",
               UserRoleAssignment.scope_id == unit_id, RolePermission.permission_key == perm)
    )
    out: list[uuid.UUID] = []
    for uid, limit in db.execute(stmt):
        if (limit is None or perm in limit) and uid not in out:
            out.append(uid)
    return out
