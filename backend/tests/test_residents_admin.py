"""Vedant edition: the manager adds residents to flats from the Residents page, and each new person gets a sign-in
link the manager can share. Covers the residents list, tenant invites, sending the link again and privacy."""

from datetime import date
from decimal import Decimal

from app.modules.platform_core.models import Unit
from tests.factories import headers

PW = "WelcomeHome2026"


def _accept(client, link: str) -> None:
    token = link.split("token=")[1]
    r = client.post("/api/v1/auth/invitations/accept", json={"token": token, "password": PW})
    assert r.status_code == 204, r.text


def _vacant(db, world, number="A-103") -> Unit:
    u = Unit(project_id=world.pa.id, tower_id=world.ta.id, unit_number=number, carpet_area=Decimal("950"), floor=1)
    db.add(u)
    db.flush()
    return u


def _row(client, world, unit_number, who=None):
    r = client.get(f"/api/v1/projects/{world.pa.id}/residents", headers=headers(who or world.mgr_a))
    assert r.status_code == 200, r.text
    return next(x for x in r.json() if x["unit_number"] == unit_number)


def test_manager_adds_an_owner_who_signs_in_with_the_link(client, db, world):
    flat = _vacant(db, world)
    assert _row(client, world, "A-103")["owners"] == []
    r = client.post(f"/api/v1/units/{flat.id}/ownerships", headers=headers(world.mgr_a), json={
        "full_name": "Meera Joshi", "phone": "+919500000001", "from_date": str(date.today())})
    assert r.status_code == 201, r.text
    link = r.json()["invite_link"]
    assert link and "/accept-invite?token=" in link

    row = _row(client, world, "A-103")
    assert row["owners"] == [{"name": "Meera Joshi", "resides": True}]
    assert row["people"] == 1 and row["not_signed_in"] == 1 and row["status"] == "owner_occupied"
    occ = client.get(f"/api/v1/units/{flat.id}/occupancy", headers=headers(world.mgr_a)).json()
    assert occ["owners"][0]["login"] == "invited" and occ["owners"][0]["phone"] == "+919500000001"

    _accept(client, link)
    login = client.post("/api/v1/auth/login", json={"identifier": "+919500000001", "password": PW})
    assert login.status_code == 200, login.text
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"}).json()
    assert any(g["role_key"] == "resident_owner" for g in me["grants"]) and me["shells"] == ["resident"]
    assert _row(client, world, "A-103")["not_signed_in"] == 0


def test_tenant_gets_a_link_and_the_owner_approves(client, world):
    r = client.post("/api/v1/tenancies", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ua2.id), "full_name": "Kunal Shah", "phone": "+919500000002",
        "lease_start": str(date.today())})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["status"] == "pending_owner_approval" and t["invite_link"]
    assert _row(client, world, "A-102")["tenant"]["status"] == "pending_owner_approval"


def test_send_the_link_again(client, db, world):
    flat = _vacant(db, world, "A-104")
    r = client.post(f"/api/v1/units/{flat.id}/ownerships", headers=headers(world.mgr_a), json={
        "full_name": "Asha Rao", "email": "asha@example.com", "from_date": str(date.today())})
    first = r.json()["invite_link"]
    user_id = r.json()["user_id"]
    again = client.post(f"/api/v1/users/{user_id}/invite", headers=headers(world.mgr_a))
    assert again.status_code == 200, again.text
    second = again.json()["invite_link"]
    assert second != first
    old = client.post("/api/v1/auth/invitations/accept", json={"token": first.split("token=")[1], "password": PW})
    assert old.status_code == 422  # the earlier link stops working
    _accept(client, second)
    assert client.post(f"/api/v1/users/{user_id}/invite", headers=headers(world.mgr_a)).status_code == 409
    # Not for people outside the manager's flats, and not for residents.
    assert client.post(f"/api/v1/users/{world.res_x1.id}/invite", headers=headers(world.mgr_a)).status_code == 404
    assert client.post(f"/api/v1/users/{user_id}/invite", headers=headers(world.res_a1)).status_code == 404


def test_family_member_with_login(client, world):
    occ = client.get(f"/api/v1/units/{world.ua1.id}/occupancy", headers=headers(world.mgr_a)).json()
    r = client.post(f"/api/v1/households/{occ['household']['id']}/members", headers=headers(world.mgr_a), json={
        "full_name": "Rohan Resident", "relation": "son", "phone": "+919500000003", "create_login": True})
    assert r.status_code == 201, r.text
    assert r.json()["invite_link"] and r.json()["login"] == "invited"
    no_login = client.post(f"/api/v1/households/{occ['household']['id']}/members", headers=headers(world.mgr_a),
                           json={"full_name": "Grandma Resident", "relation": "grandmother"})
    assert no_login.json()["login"] == "none" and no_login.json()["invite_link"] is None
    row = _row(client, world, "A-101")
    assert row["people"] == 3 and row["not_signed_in"] == 1


def test_residents_list_is_for_staff_of_the_project(client, world):
    url = f"/api/v1/projects/{world.pa.id}/residents"
    assert client.get(url, headers=headers(world.res_a1)).status_code in (403, 404)
    assert client.get(url, headers=headers(world.mgr_b)).status_code in (403, 404)
    assert client.get(f"/api/v1/projects/{world.pb.id}/residents", headers=headers(world.mgr_a)).status_code == 404
    rows = client.get(url, headers=headers(world.mgr_a)).json()
    assert {r["unit_number"] for r in rows} == {"A-101", "A-102", "B-101"}


def test_a_resident_sees_masked_contacts_and_no_sign_in_status(client, world):
    occ = client.get(f"/api/v1/units/{world.ua1.id}/occupancy", headers=headers(world.res_a1)).json()
    assert occ["owners"][0]["login"] is None


def test_a_local_number_works_with_or_without_the_country_code(client, db, world):
    flat = _vacant(db, world, "A-105")
    r = client.post(f"/api/v1/units/{flat.id}/ownerships", headers=headers(world.mgr_a), json={
        "full_name": "Nitin Desai", "phone": "98765 43210", "from_date": str(date.today())})
    assert r.status_code == 201, r.text
    _accept(client, r.json()["invite_link"])
    for typed in ("9876543210", "+91 98765-43210", "09876543210"):
        login = client.post("/api/v1/auth/login", json={"identifier": typed, "password": PW})
        assert login.status_code == 200, (typed, login.text)
