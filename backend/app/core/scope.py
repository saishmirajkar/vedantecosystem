"""The Scope Resolver.

Every API call, background job acting on behalf of a user, and AI tool call resolves an `AccessContext` from the
authenticated user's active role assignments. This module is the ONLY place that decides whether a grant covers a
target; endpoints and tools must not reimplement it.

Coverage rules (see docs/ROLES_AND_PERMISSIONS.md):
* company grant → everything
* project grant → rows of that project
* tower grant   → rows with that tower_id, or whose unit belongs to that tower; project-level rows of the tower's
                  project for project-content permissions only
* unit grant    → rows with that unit_id; project-level rows of the unit's project for project-content permissions only

Out-of-scope access raises NotFound (404) so existence is never disclosed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import and_, false, or_, select, true
from sqlalchemy.orm import Session

from app.core.errors import Forbidden, NotFound
from app.modules.platform_core.models import Unit, User, UserRoleAssignment
from app.modules.platform_core.rbac_defaults import PROJECT_CONTENT_PERMISSIONS


@dataclass(frozen=True)
class Grant:
    assignment_id: uuid.UUID
    role_key: str
    role_name: str
    shell: str
    permissions: frozenset[str]
    scope_type: str  # company | project | tower | unit
    scope_id: uuid.UUID | None
    project_id: uuid.UUID | None
    tower_unit_ids: frozenset[uuid.UUID] = frozenset()
    unit_tower_id: uuid.UUID | None = None  # for unit grants: the unit's tower

    def covers(self, perm: str, project_id: uuid.UUID | None, tower_id: uuid.UUID | None,
               unit_id: uuid.UUID | None) -> bool:
        if perm not in self.permissions:
            return False
        if self.scope_type == "company":
            return True
        if self.scope_type == "project":
            return project_id is not None and project_id == self.project_id
        if unit_id is None and perm in PROJECT_CONTENT_PERMISSIONS:
            # project-level content (tower_id None) or tower-level content of the grant's own tower
            if project_id is None or project_id != self.project_id:
                return False
            if tower_id is None:
                return True
            own_tower = self.scope_id if self.scope_type == "tower" else self.unit_tower_id
            return tower_id == own_tower
        if unit_id is None and tower_id is None:
            return False
        if self.scope_type == "tower":
            return (tower_id is not None and tower_id == self.scope_id) or (
                unit_id is not None and unit_id in self.tower_unit_ids)
        if self.scope_type == "unit":
            return unit_id is not None and unit_id == self.scope_id
        return False


@dataclass
class ScopeFilter:
    """Materialised scope for one permission, used to build WHERE clauses."""

    all: bool = False
    project_ids: set[uuid.UUID] = field(default_factory=set)
    tower_ids: set[uuid.UUID] = field(default_factory=set)
    unit_ids: set[uuid.UUID] = field(default_factory=set)
    content_project_ids: set[uuid.UUID] = field(default_factory=set)

    @property
    def empty(self) -> bool:
        return not (self.all or self.project_ids or self.tower_ids or self.unit_ids or self.content_project_ids)


@dataclass
class AccessContext:
    user: User
    grants: list[Grant]
    request_id: str | None = None
    actor_type: str = "user"  # user | ai | system

    @property
    def user_id(self) -> uuid.UUID:
        return self.user.id

    # ---------------------------------------------------------------- decisions
    def can(self, perm: str, *, project_id: uuid.UUID | None = None, tower_id: uuid.UUID | None = None,
            unit_id: uuid.UUID | None = None) -> bool:
        return any(g.covers(perm, project_id, tower_id, unit_id) for g in self.grants)

    def can_on(self, perm: str, obj: object) -> bool:
        return self.can(perm, project_id=getattr(obj, "project_id", None), tower_id=getattr(obj, "tower_id", None),
                        unit_id=getattr(obj, "unit_id", None))

    def has_permission_anywhere(self, perm: str) -> bool:
        return any(perm in g.permissions for g in self.grants)

    def require_anywhere(self, perm: str) -> None:
        if not self.has_permission_anywhere(perm):
            raise Forbidden()

    def require(self, perm: str, *, project_id: uuid.UUID | None = None, tower_id: uuid.UUID | None = None,
                unit_id: uuid.UUID | None = None, visible_perm: str | None = None) -> None:
        """Raise 403 if the target is visible to the user (via `visible_perm`, if given) but `perm` is missing,
        otherwise 404. Without `visible_perm`, a missing grant raises 404 when the user has no visibility at all."""
        if self.can(perm, project_id=project_id, tower_id=tower_id, unit_id=unit_id):
            return
        probe = visible_perm or perm
        if visible_perm and self.can(probe, project_id=project_id, tower_id=tower_id, unit_id=unit_id):
            raise Forbidden()
        if self._sees_anything(project_id, tower_id, unit_id):
            raise Forbidden()
        raise NotFound()

    def require_on(self, perm: str, obj: object, visible_perm: str | None = None) -> None:
        self.require(perm, project_id=getattr(obj, "project_id", None), tower_id=getattr(obj, "tower_id", None),
                     unit_id=getattr(obj, "unit_id", None), visible_perm=visible_perm)

    def _sees_anything(self, project_id, tower_id, unit_id) -> bool:
        for g in self.grants:
            if unit_id is None and tower_id is None and project_id is not None and g.project_id == project_id:
                return True
            if g.scope_type == "company":
                return True
            if g.scope_type == "project" and g.project_id == project_id:
                return True
            if g.scope_type == "tower" and (tower_id == g.scope_id or (unit_id in g.tower_unit_ids)):
                return True
            if g.scope_type == "unit" and unit_id is not None and unit_id == g.scope_id:
                return True
        return False

    # ---------------------------------------------------------------- query scoping
    def scope_for(self, perm: str) -> ScopeFilter:
        sf = ScopeFilter()
        for g in self.grants:
            if perm not in g.permissions:
                continue
            if g.scope_type == "company":
                sf.all = True
            elif g.scope_type == "project" and g.project_id:
                sf.project_ids.add(g.project_id)
            elif g.scope_type == "tower" and g.scope_id:
                sf.tower_ids.add(g.scope_id)
                sf.unit_ids.update(g.tower_unit_ids)
                if perm in PROJECT_CONTENT_PERMISSIONS and g.project_id:
                    sf.content_project_ids.add(g.project_id)
            elif g.scope_type == "unit" and g.scope_id:
                sf.unit_ids.add(g.scope_id)
                if perm in PROJECT_CONTENT_PERMISSIONS and g.project_id:
                    sf.content_project_ids.add(g.project_id)
        return sf

    def apply(self, stmt, model, perm: str):
        """Restrict a SELECT on a scoped model to rows covered by `perm`."""
        return stmt.where(self.clause(model, perm))

    def clause(self, model, perm: str):
        sf = self.scope_for(perm)
        if sf.all:
            return true()
        conds = []
        if sf.project_ids:
            conds.append(model.project_id.in_(sf.project_ids))
        unit_col = getattr(model, "unit_id", None)
        if unit_col is None and getattr(model, "__tablename__", None) == "units":
            unit_col = model.id
        if sf.tower_ids:
            if hasattr(model, "tower_id"):
                conds.append(model.tower_id.in_(sf.tower_ids))
            elif unit_col is not None:
                from app.modules.platform_core.models import Unit

                conds.append(unit_col.in_(select(Unit.id).where(Unit.tower_id.in_(sf.tower_ids))))
        if sf.unit_ids and unit_col is not None:
            conds.append(unit_col.in_(sf.unit_ids))
        if sf.content_project_ids:
            level = [model.project_id.in_(sf.content_project_ids)]
            if hasattr(model, "unit_id"):
                level.append(model.unit_id.is_(None))
            if hasattr(model, "tower_id"):
                # tower-level content rows are visible only to residents of that tower
                tower_ok = model.tower_id.is_(None)
                own_towers = self._content_tower_ids(perm)
                if own_towers:
                    tower_ok = or_(tower_ok, model.tower_id.in_(own_towers))
                level.append(tower_ok)
            conds.append(and_(*level))
        return or_(*conds) if conds else false()

    def project_ids_for(self, perm: str) -> set[uuid.UUID] | None:
        """Project ids where `perm` applies at project level or above; None means all projects."""
        sf = self.scope_for(perm)
        if sf.all:
            return None
        return sf.project_ids | sf.content_project_ids

    # ---------------------------------------------------------------- convenience
    @property
    def unit_ids(self) -> set[uuid.UUID]:
        return {g.scope_id for g in self.grants if g.scope_type == "unit" and g.scope_id}

    def unit_ids_for(self, perm: str) -> set[uuid.UUID]:
        return {g.scope_id for g in self.grants if g.scope_type == "unit" and g.scope_id and perm in g.permissions}

    def _content_tower_ids(self, perm: str) -> set[uuid.UUID]:
        out: set[uuid.UUID] = set()
        for g in self.grants:
            if perm not in g.permissions:
                continue
            if g.scope_type == "tower" and g.scope_id:
                out.add(g.scope_id)
            elif g.scope_type == "unit" and g.unit_tower_id:
                out.add(g.unit_tower_id)
        return out

    @property
    def member_project_ids(self) -> set[uuid.UUID]:
        return {g.project_id for g in self.grants if g.project_id}

    @property
    def is_company_wide(self) -> bool:
        return any(g.scope_type == "company" for g in self.grants)

    @property
    def shells(self) -> list[str]:
        order = ["owner", "manager", "resident", "technician", "gate", "desk", "contractor"]
        present = {g.shell for g in self.grants}
        return [s for s in order if s in present]

    @property
    def permissions(self) -> set[str]:
        out: set[str] = set()
        for g in self.grants:
            out |= g.permissions
        return out


def build_access_context(db: Session, user: User, request_id: str | None = None) -> AccessContext:
    now = datetime.now(UTC)
    rows = db.execute(
        select(UserRoleAssignment).where(UserRoleAssignment.user_id == user.id, UserRoleAssignment.is_active.is_(True))
    ).scalars().all()
    grants: list[Grant] = []
    tower_ids = {r.scope_id for r in rows if r.scope_type == "tower" and r.scope_id}
    tower_units: dict[uuid.UUID, set[uuid.UUID]] = {t: set() for t in tower_ids}
    if tower_ids:
        for uid, tid in db.execute(select(Unit.id, Unit.tower_id).where(Unit.tower_id.in_(tower_ids))):
            tower_units[tid].add(uid)
    unit_scope_ids = {r.scope_id for r in rows if r.scope_type == "unit" and r.scope_id}
    unit_tower_map: dict[uuid.UUID, uuid.UUID | None] = {}
    if unit_scope_ids:
        unit_tower_map = dict(db.execute(select(Unit.id, Unit.tower_id).where(Unit.id.in_(unit_scope_ids))).all())
    for r in rows:
        if r.starts_at and r.starts_at > now:
            continue
        if r.ends_at and r.ends_at <= now:
            continue
        perms = frozenset(r.role.permission_keys)
        if r.permission_limit is not None:
            perms = perms & frozenset(r.permission_limit)
        grants.append(Grant(
            assignment_id=r.id, role_key=r.role.key, role_name=r.role.name, shell=r.role.shell,
            permissions=perms, scope_type=r.scope_type, scope_id=r.scope_id, project_id=r.project_id,
            tower_unit_ids=frozenset(tower_units.get(r.scope_id, set())) if r.scope_type == "tower" else frozenset(),
            unit_tower_id=unit_tower_map.get(r.scope_id) if r.scope_type == "unit" else None,
        ))
    return AccessContext(user=user, grants=grants, request_id=request_id)


def get_scoped_or_404(db: Session, ctx: AccessContext, model, obj_id: uuid.UUID, perm: str):
    """Load a scoped row by id and ensure `perm` covers it; 404 otherwise (no existence leak)."""
    obj = db.get(model, obj_id)
    if obj is None or not ctx.can_on(perm, obj):
        raise NotFound()
    return obj
