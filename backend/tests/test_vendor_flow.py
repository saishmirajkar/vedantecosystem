"""Vedant edition: no helpdesk, vendor or technician logins. The manager gives each job to the in-house maintenance
team or a vendor firm and records its progress; the resident follows the request through a progress view that never
shows costs, internal notes or staff contact details."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.core.utils import utcnow
from app.modules.notifications.models import Notification
from app.modules.platform_core.rbac_defaults import RETIRED_ROLES, ROLES
from tests.factories import headers
from tests.test_property import raise_ticket


def _vendor(client, world, name="Shree Plumbing Works"):
    r = client.post("/api/v1/vendors", headers=headers(world.mgr_a), json={"name": name, "services": ["plumbing"]})
    assert r.status_code == 201, r.text
    return r.json()


def _titles(db, user):
    return [n.title for n in db.execute(select(Notification).where(Notification.user_id == user.id)
                                        .order_by(Notification.created_at)).scalars()]


def test_retired_roles_are_not_offered(client, world):
    for key in RETIRED_ROLES:
        assert key not in ROLES
    for i, key in enumerate(("helpdesk", "technician")):
        r = client.post("/api/v1/users", headers=headers(world.admin), json={
            "full_name": "Hema Desk", "email": f"hema{i}@example.com", "send_invite": False, "role_key": key,
            "scope_type": "project", "scope_id": str(world.pa.id)})
        assert r.status_code == 422, key


def test_manager_runs_a_vendor_job_and_the_resident_follows_it(client, db, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    vendor = _vendor(client, world)
    m = headers(world.mgr_a)

    # Assign the vendor straight from the request.
    r = client.post("/api/v1/work-orders", headers=m, json={"service_request_id": sr["id"], "title": "Fix tap",
                                                           "vendor_id": vendor["id"], "estimated_cost": "800"})
    assert r.status_code == 201, r.text
    wo = r.json()
    assert wo["status"] == "assigned" and wo["vendor_name"] == "Shree Plumbing Works"
    detail = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()
    assert detail["status"] == "assigned"
    p = detail["progress"]
    assert p["assignee"] == {"kind": "vendor", "name": "Shree Plumbing Works", "visit_at": None,
                             "work_status": "assigned"}
    assert [s["key"] for s in p["steps"] if s["done"]] == ["received", "accepted", "assigned"]
    assert next(s for s in p["steps"] if s["current"])["key"] == "scheduled"

    # The manager sets the visit time: the request is scheduled and the resident told when.
    visit = (utcnow() + timedelta(days=1)).replace(microsecond=0)
    r = client.patch(f"/api/v1/work-orders/{wo['id']}", headers=m, json={"scheduled_start": visit.isoformat()})
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()
    assert detail["status"] == "scheduled"
    assert detail["progress"]["assignee"]["visit_at"] is not None
    assert any(h["text"] == "Visit scheduled" and h["note"].startswith("Visit on ") for h in detail["progress"]["history"])

    # Vendors have no login: the manager records the start (no visit code) and the completion (no photo).
    r = client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=m, json={})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/work-orders/{wo['id']}/complete", headers=m,
                    json={"completion_notes": "Washer replaced by the vendor", "actual_cost": "750"})
    assert r.status_code == 200, r.text

    detail = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()
    assert detail["status"] == "resolved"
    p = detail["progress"]
    assert [s["key"] for s in p["steps"] if s["done"]] == ["received", "accepted", "assigned", "scheduled", "started",
                                                           "fixed"]
    assert next(s for s in p["steps"] if s["current"])["key"] == "confirmed"
    # Residents never see costs or internal material.
    text = str(detail)
    assert not any(f"'{v}" in text for v in ("750", "800")), "a cost reached the resident"
    assert "cost" not in str(detail["work_orders"])
    assert "Escalated" not in str(p["history"])

    titles = _titles(db, world.res_a1)
    assert any(t.endswith(": assigned") for t in titles)
    assert any(": visit on " in t for t in titles)
    assert any(t.endswith(": work started") for t in titles)
    assert any(t.endswith(" resolved") for t in titles)

    # The resident confirms; the last step completes.
    r = client.post(f"/api/v1/service-requests/{sr['id']}/confirm-resolution", headers=headers(world.res_a1),
                    json={"rating": 5})
    assert r.status_code == 200, r.text
    p = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()["progress"]
    assert all(s["done"] for s in p["steps"]) and not any(s["current"] for s in p["steps"])
    assert p["history"][-1]["text"] == "Confirmed fixed, rated 5 of 5"


def test_in_house_team_job_is_recorded_by_the_manager(client, db, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    m = headers(world.mgr_a)
    choices = client.get(f"/api/v1/projects/{world.pa.id}/work-order-assignees", headers=m).json()
    assert choices[0]["vendor_id"] == str(world.team.id) and choices[0]["kind"] == "in-house team"
    wo = client.post("/api/v1/work-orders", headers=m, json={
        "service_request_id": sr["id"], "title": "Fix tap", "vendor_id": str(world.team.id)}).json()
    assert wo["vendor_in_house"] is True and wo["vendor_name"] == "In-house maintenance team"
    p = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()["progress"]
    assert p["assignee"] == {"kind": "team", "name": "In-house maintenance team", "visit_at": None,
                             "work_status": "assigned"}
    # No visit code and no photo: nobody from the team logs in, the manager records the work.
    assert client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=m, json={}).status_code == 200
    r = client.post(f"/api/v1/work-orders/{wo['id']}/complete", headers=m, json={"completion_notes": "Washer replaced"})
    assert r.status_code == 200, r.text
    d = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()
    assert d["status"] == "resolved"
    events = client.get(f"/api/v1/work-orders/{wo['id']}", headers=m).json()
    assert "Recorded by the facility team" in str(events)
    assert "Ticket " + sr["number"] + ": work started" in _titles(db, world.res_a1)


def test_manager_adds_named_staff_and_assigns_them(client, db, world):
    m = headers(world.mgr_a)
    r = client.post("/api/v1/vendors", headers=m, json={"name": "Ramesh Patil", "phone": "+910000000311",
                                                         "services": ["plumbing"], "is_individual": True})
    assert r.status_code == 201, r.text
    ramesh = r.json()
    assert ramesh["is_in_house"] is True and ramesh["is_individual"] is True
    _vendor(client, world)
    kinds = [(c["name"], c["kind"]) for c in client.get(
        f"/api/v1/projects/{world.pa.id}/work-order-assignees", headers=m).json()]
    assert kinds[:3] == [("In-house maintenance team", "in-house team"), ("Ramesh Patil", "in-house staff"),
                         ("Shree Plumbing Works", "vendor")]
    sr = raise_ticket(client, world.res_a1, world.ua1)
    wo = client.post("/api/v1/work-orders", headers=m, json={
        "service_request_id": sr["id"], "title": "Fix tap", "vendor_id": ramesh["id"]}).json()
    assert wo["vendor_individual"] is True and wo["vendor_name"] == "Ramesh Patil"
    p = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()["progress"]
    assert p["assignee"]["kind"] == "team" and p["assignee"]["name"] == "Ramesh"  # first name only, no phone
    assert "+910000000311" not in str(p)
    assert "Ticket " + sr["number"] + ": assigned" in _titles(db, world.res_a1)
    assert client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=m, json={}).status_code == 200
    # Deactivated people are no longer offered for new jobs; their open jobs stay with them.
    assert client.patch(f"/api/v1/vendors/{ramesh['id']}", headers=m, json={"is_active": False}).status_code == 200
    names = [c["name"] for c in client.get(f"/api/v1/projects/{world.pa.id}/work-order-assignees", headers=m).json()]
    assert "Ramesh Patil" not in names


def test_residents_cannot_add_staff_or_vendors(client, world):
    r = client.post("/api/v1/vendors", headers=headers(world.res_a1), json={"name": "Me", "is_individual": True})
    assert r.status_code in (403, 404)


def test_a_name_can_be_on_the_list_only_once(client, world):
    h = headers(world.mgr_a)
    first = client.post("/api/v1/vendors", headers=h, json={"name": "Sunil Pawar", "is_individual": True})
    assert first.status_code == 201, first.text
    again = client.post("/api/v1/vendors", headers=h, json={"name": "  sunil pawar ", "is_individual": True})
    assert again.status_code == 409
    other = client.post("/api/v1/vendors", headers=h, json={"name": "Pawar Electricals"}).json()
    assert client.patch(f"/api/v1/vendors/{other['id']}", headers=h, json={"name": "Sunil Pawar"}).status_code == 409
    keep = client.patch(f"/api/v1/vendors/{first.json()['id']}", headers=h, json={"name": "Sunil Pawar", "phone": "+910000000777"})
    assert keep.status_code == 200, keep.text


def test_assignee_list_is_for_the_project_manager_only(client, world):
    url = f"/api/v1/projects/{world.pa.id}/work-order-assignees"
    assert client.get(url, headers=headers(world.res_a1)).status_code in (403, 404)
    assert client.get(url, headers=headers(world.mgr_b)).status_code in (403, 404)


def test_a_client_defined_field_role_still_needs_the_visit_code(client, world):
    """Clients may define their own field role (no default one ships). A job given to such a person keeps the
    visit-code and photo checks, and residents see the first name only."""
    sr = raise_ticket(client, world.res_a1, world.ua1)
    r = client.post("/api/v1/work-orders", headers=headers(world.mgr_a), json={
        "service_request_id": sr["id"], "title": "Fix tap", "assignee_user_id": str(world.tech.id)})
    wo = r.json()
    p = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()["progress"]
    assert p["assignee"]["kind"] == "team" and p["assignee"]["name"] == "Tara"  # "Tara Tech": first name only
    r = client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=headers(world.mgr_a), json={})
    assert r.status_code == 422


def test_a_neighbour_cannot_follow_someone_elses_request(client, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a2)).status_code == 404
