"""Scope isolation: residents see only their units, managers only their projects; out-of-scope reads are 404."""

import uuid

from tests.factories import headers


def ids(resp):
    assert resp.status_code == 200, resp.text
    body = resp.json()
    items = body["items"] if isinstance(body, dict) and "items" in body else body
    return {i["id"] for i in items}


def test_resident_sees_only_own_unit(client, world):
    h = headers(world.res_a1)
    assert ids(client.get("/api/v1/units", headers=h)) == {str(world.ua1.id)}
    assert client.get(f"/api/v1/units/{world.ua1.id}", headers=h).status_code == 200
    # Neighbour in the same tower, other tower, other project: all hidden as 404.
    for unit in (world.ua2, world.ub1, world.ux1):
        r = client.get(f"/api/v1/units/{unit.id}", headers=h)
        assert r.status_code == 404, (unit.unit_number, r.text)
        assert r.json()["error"]["code"] == "not_found"
    # Unknown id looks identical to an out-of-scope id.
    assert client.get(f"/api/v1/units/{uuid.uuid4()}", headers=h).json()["error"]["message"] == \
        client.get(f"/api/v1/units/{world.ua2.id}", headers=h).json()["error"]["message"]


def test_resident_projects_and_occupancy(client, world):
    h = headers(world.res_a1)
    assert ids(client.get("/api/v1/projects", headers=h)) == {str(world.pa.id)}
    assert client.get(f"/api/v1/projects/{world.pb.id}", headers=h).status_code == 404
    assert client.get(f"/api/v1/units/{world.ua1.id}/occupancy", headers=h).status_code == 200
    assert client.get(f"/api/v1/units/{world.ua2.id}/occupancy", headers=h).status_code == 404


def test_manager_scoped_to_project(client, world):
    h = headers(world.mgr_a)
    assert ids(client.get("/api/v1/units", headers=h)) == {str(world.ua1.id), str(world.ua2.id), str(world.ub1.id)}
    assert ids(client.get("/api/v1/projects", headers=h)) == {str(world.pa.id)}
    assert client.get(f"/api/v1/units/{world.ux1.id}", headers=h).status_code == 404
    assert client.get(f"/api/v1/projects/{world.pb.id}", headers=h).status_code == 404
    # Filtering explicitly by a foreign project returns nothing rather than leaking.
    assert ids(client.get(f"/api/v1/units?project_id={world.pb.id}", headers=h)) == set()
    hb = headers(world.mgr_b)
    assert ids(client.get("/api/v1/units", headers=hb)) == {str(world.ux1.id)}


def test_tower_scoped_helpdesk(client, world):
    h = headers(world.helpdesk_tb)
    assert ids(client.get("/api/v1/units", headers=h)) == {str(world.ub1.id)}
    assert client.get(f"/api/v1/units/{world.ua1.id}", headers=h).status_code == 404


def test_owner_and_admin_company_wide(client, world):
    for user in (world.owner, world.admin):
        got = ids(client.get("/api/v1/units", headers=headers(user)))
        assert got == {str(u.id) for u in (world.ua1, world.ua2, world.ub1, world.ux1)}


def test_owner_role_is_read_only_on_settings(client, world):
    r = client.patch(f"/api/v1/projects/{world.pa.id}/settings", headers=headers(world.res_a1),
                     json={"billing": {"due_days": 5}})
    assert r.status_code in (403, 404)
    r = client.patch(f"/api/v1/projects/{world.pb.id}/settings", headers=headers(world.mgr_a),
                     json={"billing": {"due_days": 5}})
    assert r.status_code == 404
    r = client.patch(f"/api/v1/projects/{world.pa.id}/settings", headers=headers(world.admin),
                     json={"billing": {"due_days": 5}})
    assert r.status_code == 200, r.text
    assert r.json()["billing"]["due_days"] == 5


def test_invalid_settings_rejected(client, world):
    r = client.patch(f"/api/v1/projects/{world.pa.id}/settings", headers=headers(world.admin),
                     json={"billing": {"due_days": -3}})
    assert r.status_code == 422


def test_users_listing_scoped_and_masked(client, world):
    r = client.get("/api/v1/users", headers=headers(world.mgr_a))
    emails = {u["email"] for u in r.json()["items"]}
    assert "xavier@example.com" not in emails  # resident of project B
    assert "rita@example.com" in emails
    # Residents cannot list users at all.
    assert client.get("/api/v1/users", headers=headers(world.res_a1)).status_code == 403


def test_audit_logs_require_permission(client, world):
    assert client.get("/api/v1/audit-logs", headers=headers(world.res_a1)).status_code == 403
    r = client.get("/api/v1/audit-logs", headers=headers(world.admin))
    assert r.status_code == 200
    assert r.json()["total"] >= 1


def test_audit_log_is_append_only(db, world):
    import pytest
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE audit_logs SET action = 'tampered'"))
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("DELETE FROM audit_logs"))
