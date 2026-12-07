"""Role assignment anti-escalation, ownership, tenancy approval by owner, household delegation."""

from datetime import date

from app.core.scope import build_access_context
from app.modules.platform_core.models import Household
from tests.factories import active_roles, headers


def test_manager_cannot_grant_company_roles_or_foreign_projects(client, world):
    h = headers(world.mgr_a)
    # Company-wide grant: forbidden.
    r = client.post(f"/api/v1/users/{world.tech.id}/role-assignments", headers=h,
                    json={"role_key": "owner", "scope_type": "company"})
    assert r.status_code == 403
    # Grant in another project: forbidden.
    r = client.post(f"/api/v1/users/{world.tech.id}/role-assignments", headers=h,
                    json={"role_key": "technician", "scope_type": "project", "scope_id": str(world.pb.id)})
    assert r.status_code == 403
    # Super-admin role at project scope includes permissions the manager lacks.
    r = client.post(f"/api/v1/users/{world.tech.id}/role-assignments", headers=h,
                    json={"role_key": "super_admin", "scope_type": "project", "scope_id": str(world.pa.id)})
    assert r.status_code == 403
    # A role within the manager's powers in their project: allowed.
    r = client.post(f"/api/v1/users/{world.desk.id}/role-assignments", headers=h,
                    json={"role_key": "technician", "scope_type": "project", "scope_id": str(world.pa.id)})
    assert r.status_code == 201, r.text


def test_resident_cannot_assign_roles(client, world):
    r = client.post(f"/api/v1/users/{world.res_a1.id}/role-assignments", headers=headers(world.res_a1),
                    json={"role_key": "facility_manager", "scope_type": "project", "scope_id": str(world.pa.id)})
    assert r.status_code == 403


def test_manager_creates_staff_user_with_invite(client, world):
    r = client.post("/api/v1/users", headers=headers(world.mgr_a), json={
        "full_name": "New Tech", "email": "newtech@example.com", "role_key": "technician",
        "scope_type": "project", "scope_id": str(world.pa.id), "staff_type": "technician", "skills": ["plumbing"]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["invite_link"] and "token=" in body["invite_link"]
    token = body["invite_link"].split("token=")[1]
    assert client.post("/api/v1/auth/invitations/accept",
                       json={"token": token, "password": "WelcomeAbove123"}).status_code == 204
    login = client.post("/api/v1/auth/login", json={"identifier": "newtech@example.com", "password": "WelcomeAbove123"})
    assert login.status_code == 200


def test_tenancy_by_manager_requires_owner_approval(client, db, world):
    r = client.post("/api/v1/tenancies", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ua1.id), "full_name": "Tina Tenant", "email": "tina@example.com",
        "lease_start": str(date.today()), "granted_permissions": ["create_ticket", "view_tickets", "pay_dues",
                                                                  "view_dues", "book_amenity"]})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["status"] == "pending_owner_approval"
    approvals = client.get("/api/v1/approvals", headers=headers(world.res_a1)).json()
    items = approvals["items"] if isinstance(approvals, dict) else approvals
    mine = [a for a in items if a["action_type"] == "tenancy.activate"]
    assert len(mine) == 1
    a = mine[0]
    # Another resident cannot see or decide it; the requesting manager cannot self-approve.
    assert client.post(f"/api/v1/approvals/{a['id']}/approve", headers=headers(world.res_a2), json={}).status_code == 404
    assert client.post(f"/api/v1/approvals/{a['id']}/approve", headers=headers(world.mgr_a),
                       json={}).status_code in (403, 404)
    # Stale hash is rejected.
    r = client.post(f"/api/v1/approvals/{a['id']}/approve", headers=headers(world.res_a1),
                    json={"params_hash": "0" * 64})
    assert r.status_code == 409
    r = client.post(f"/api/v1/approvals/{a['id']}/approve", headers=headers(world.res_a1),
                    json={"params_hash": a["params_hash"]})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "executed"
    # Tenant now has a unit-scoped, permission-limited grant; owner moved to non-resident owner.
    from sqlalchemy import select

    from app.modules.platform_core.models import User

    tina = db.execute(select(User).where(User.email == "tina@example.com")).scalar_one()
    assert active_roles(db, tina) == ["tenant"]
    assert active_roles(db, world.res_a1) == ["non_resident_owner"]
    tctx = build_access_context(db, tina)
    unit = dict(project_id=world.pa.id, tower_id=world.ta.id, unit_id=world.ua1.id)
    assert tctx.can("create_ticket", **unit)
    assert not tctx.can("manage_household", **unit)  # not granted by the owner
    # Deciding twice is not possible.
    assert client.post(f"/api/v1/approvals/{a['id']}/approve", headers=headers(world.res_a1),
                       json={}).status_code in (409, 422)


def test_tenancy_by_owner_activates_immediately_and_hides_owner_household(client, db, world):
    r = client.post("/api/v1/tenancies", headers=headers(world.res_a2), json={
        "unit_id": str(world.ua2.id), "full_name": "Tom Tenant", "phone": "+919555555555",
        "lease_start": str(date.today())})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "active"
    # The owner can no longer see the new (tenant) household's private member list.
    hh = db.query(Household).filter(Household.unit_id == world.ua2.id, Household.active_to.is_(None)).one()
    r = client.get(f"/api/v1/households/{hh.id}/members", headers=headers(world.res_a2))
    assert r.status_code in (403, 404)
    # A second tenancy on the same unit conflicts.
    r = client.post("/api/v1/tenancies", headers=headers(world.res_a2), json={
        "unit_id": str(world.ua2.id), "full_name": "Other Tenant", "phone": "+919666666666",
        "lease_start": str(date.today())})
    assert r.status_code == 409


def test_other_resident_cannot_create_tenancy(client, world):
    r = client.post("/api/v1/tenancies", headers=headers(world.res_a2), json={
        "unit_id": str(world.ua1.id), "full_name": "Sneaky", "phone": "+919777777777",
        "lease_start": str(date.today())})
    assert r.status_code == 404


def test_tenant_permissions_cannot_exceed_delegable(client, world):
    r = client.post("/api/v1/tenancies", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "full_name": "Greedy", "phone": "+919888888888",
        "lease_start": str(date.today()), "granted_permissions": ["manage_settings"]})
    assert r.status_code == 422


def test_household_member_delegation(client, db, world):
    hh = client.get("/api/v1/households/mine", headers=headers(world.res_a1)).json()[0]
    r = client.post(f"/api/v1/households/{hh['id']}/members", headers=headers(world.res_a1), json={
        "full_name": "Kiran Kid", "relation": "child", "email": "kiran@example.com", "create_login": True,
        "delegated_permissions": ["view_tickets", "book_amenity"]})
    assert r.status_code == 201, r.text
    from sqlalchemy import select

    from app.modules.platform_core.models import User

    kid = db.execute(select(User).where(User.email == "kiran@example.com")).scalar_one()
    kctx = build_access_context(db, kid)
    unit = dict(project_id=world.pa.id, tower_id=world.ta.id, unit_id=world.ua1.id)
    assert kctx.can("view_tickets", **unit)
    assert not kctx.can("pay_dues", **unit)
    assert not kctx.can("view_tickets", project_id=world.pa.id, tower_id=world.ta.id, unit_id=world.ua2.id)
    # The member cannot delegate further (no manage_household).
    r = client.post(f"/api/v1/households/{hh['id']}/members", headers=headers(kid), json={
        "full_name": "Friend", "create_login": True, "email": "friend@example.com"})
    assert r.status_code in (403, 404)
    # A neighbour cannot add members to this household.
    r = client.post(f"/api/v1/households/{hh['id']}/members", headers=headers(world.res_a2), json={
        "full_name": "Intruder"})
    assert r.status_code == 404
    # Delegating non-delegable permissions is rejected.
    r = client.post(f"/api/v1/households/{hh['id']}/members", headers=headers(world.res_a1), json={
        "full_name": "Bad", "email": "bad@example.com", "create_login": True, "delegated_permissions": ["manage_users"]})
    assert r.status_code == 422


def test_removed_member_loses_access(client, db, world):
    hh = client.get("/api/v1/households/mine", headers=headers(world.res_a1)).json()[0]
    m = client.post(f"/api/v1/households/{hh['id']}/members", headers=headers(world.res_a1), json={
        "full_name": "Temp Member", "email": "temp@example.com", "create_login": True}).json()
    from sqlalchemy import select

    from app.modules.platform_core.models import User

    temp = db.execute(select(User).where(User.email == "temp@example.com")).scalar_one()
    assert client.get(f"/api/v1/units/{world.ua1.id}", headers=headers(temp)).status_code == 200
    assert client.delete(f"/api/v1/household-members/{m['id']}", headers=headers(world.res_a1)).status_code == 204
    assert client.get(f"/api/v1/units/{world.ua1.id}", headers=headers(temp)).status_code == 404


def test_member_contact_masking_for_neighbours_and_staff(client, world):
    # Security staff list users with masked phone numbers.
    r = client.get(f"/api/v1/units/{world.ua1.id}/occupancy", headers=headers(world.guard))
    assert r.status_code == 200, r.text
    text = r.text
    assert "+919111111111" not in text
