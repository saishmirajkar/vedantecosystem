"""Household: domestic staff with recurring gate passes, suspension and attendance; vehicles (uniqueness, gate
lookup); pets and appliances with auto-reminders; reminder recurrence and notification job; document vault privacy
between a tenant household and a non-resident owner; summary and calendar; isolation."""

from datetime import date, timedelta

from sqlalchemy import select

from app.core.utils import local_today
from app.modules.household import service
from app.modules.household.models import HouseholdReminder
from app.modules.notifications.models import Notification
from app.modules.platform_core.models import User
from app.modules.platform_core.service import project_timezone
from tests.factories import headers

API = "/api/v1"
PDF = b"%PDF-1.4\n" + b"0" * 64


def today(db, world):
    return local_today(project_timezone(db, world.pa))


def add_maid(client, user, unit, name="Meena", phone="+919800000001"):
    r = client.post(f"{API}/domestic-staff", headers=headers(user), json={
        "unit_id": str(unit.id), "full_name": name, "staff_role": "maid", "phone": phone,
        "working_days": [0, 1, 2, 3, 4, 5, 6], "start_time": "07:00", "end_time": "11:00"})
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------------------------ domestic staff
def test_domestic_staff_pass_entry_and_attendance(client, db, world):
    link = add_maid(client, world.res_a1, world.ua1)
    assert link["gate_code"] and link["gate_token"] and link["other_households"] == 0
    # the same person also works for A-102: matched by phone, but the households never see each other
    link2 = add_maid(client, world.res_a2, world.ua2)
    assert link2["staff_id"] == link["staff_id"] and link2["other_households"] == 1
    assert link2["gate_code"] != link["gate_code"]
    # the recurring pass works at the gate more than once and records the staff member
    for _ in range(2):
        r = client.post(f"{API}/gate/entries", headers=headers(world.guard),
                        json={"project_id": str(world.pa.id), "code": link["gate_code"]})
        assert r.status_code == 201, r.text
        assert r.json()["entry_type"] == "domestic_staff" and r.json()["domestic_staff_id"] == link["staff_id"]
    att = client.get(f"{API}/domestic-staff/links/{link['link_id']}/attendance", headers=headers(world.res_a1)).json()
    assert att["present_days"] == 1 and att["days"][0]["entries"] == 2
    # neighbour cannot read it; building staff cannot either
    assert client.get(f"{API}/domestic-staff/links/{link['link_id']}/attendance",
                      headers=headers(world.res_a2)).status_code == 404
    assert client.get(f"{API}/domestic-staff", headers=headers(world.mgr_a)).json() == []


def test_suspend_and_resume_staff_access(client, db, world):
    link = add_maid(client, world.res_a1, world.ua1)
    url = f"{API}/domestic-staff/links/{link['link_id']}"
    r = client.post(f"{url}/suspend", headers=headers(world.res_a1))
    assert r.status_code == 200 and r.json()["status"] == "suspended" and r.json()["gate_code"] is None
    v = client.post(f"{API}/gate/verify", headers=headers(world.guard),
                    json={"project_id": str(world.pa.id), "code": link["gate_code"]}).json()
    assert v["valid"] is False
    r = client.post(f"{url}/resume", headers=headers(world.res_a1))
    assert r.status_code == 200 and r.json()["status"] == "active"
    code = r.json()["gate_code"]
    v = client.post(f"{API}/gate/verify", headers=headers(world.guard),
                    json={"project_id": str(world.pa.id), "code": code}).json()
    assert v["valid"] is True
    assert client.post(f"{url}/revoke", headers=headers(world.res_a2)).status_code == 404
    assert client.post(f"{url}/revoke", headers=headers(world.res_a1)).status_code == 200
    assert client.post(f"{url}/resume", headers=headers(world.res_a1)).status_code == 409


def test_staff_name_rejects_id_numbers(client, world):
    r = client.post(f"{API}/domestic-staff", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "full_name": "Meena 1234 5678 9012", "staff_role": "maid"})
    assert r.status_code == 422


# ------------------------------------------------------------------ vehicles
def test_vehicle_uniqueness_and_gate_lookup(client, db, world):
    r = client.post(f"{API}/vehicles", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "registration_number": "mh 12 ab-1234", "make_model": "Hatchback"})
    assert r.status_code == 201, r.text
    assert r.json()["registration_number"] == "MH12AB1234"
    assert client.post(f"{API}/vehicles", headers=headers(world.res_a2), json={
        "unit_id": str(world.ua2.id), "registration_number": "MH12AB1234"}).status_code == 409
    look = client.get(f"{API}/vehicles/lookup", headers=headers(world.guard),
                      params={"project_id": str(world.pa.id), "registration": "MH 12 AB 1234"}).json()
    assert look == {"registered": True, "registration_number": "MH12AB1234", "unit_number": "A-101",
                    "vehicle_type": "car", "make_model": "Hatchback", "parking_slot": None}
    assert client.get(f"{API}/vehicles/lookup", headers=headers(world.res_a2),
                      params={"project_id": str(world.pa.id), "registration": "MH12AB1234"}).status_code in (403, 404)
    assert client.get(f"{API}/vehicles", headers=headers(world.res_a2)).json() == []
    vid = r.json()["id"]
    assert client.delete(f"{API}/vehicles/{vid}", headers=headers(world.res_a2)).status_code == 404
    assert client.delete(f"{API}/vehicles/{vid}", headers=headers(world.res_a1)).status_code == 204
    # once removed, the registration can be used again
    assert client.post(f"{API}/vehicles", headers=headers(world.res_a2), json={
        "unit_id": str(world.ua2.id), "registration_number": "MH12AB1234"}).status_code == 201


# ------------------------------------------------------------------ appliances & reminders
def test_appliance_service_reminders_roll_forward(client, db, world):
    t = today(db, world)
    r = client.post(f"{API}/appliances", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "appliance_type": "water_purifier", "brand": "AquaPure",
        "purchase_date": str(t - timedelta(days=80)), "service_interval_days": 90,
        "warranty_end": str(t + timedelta(days=200))})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["next_service_date"] == str(t + timedelta(days=10)) and a["warranty_active"] is True
    reminders = client.get(f"{API}/household-reminders", headers=headers(world.res_a1)).json()
    kinds = {x["reminder_type"]: x for x in reminders}
    assert kinds["appliance_service"]["due_date"] == str(t + timedelta(days=10))
    assert "warranty_expiry" in kinds
    # marking the service reminder done records the service and rolls it forward
    r = client.post(f"{API}/household-reminders/{kinds['appliance_service']['id']}/done",
                    headers=headers(world.res_a1))
    assert r.status_code == 200 and r.json()["due_date"] == str(t + timedelta(days=90))
    assert client.get(f"{API}/appliances", headers=headers(world.res_a1)).json()[0]["last_service_date"] == str(t)


def test_recurring_reminder_and_notification_job(client, db, world):
    t = today(db, world)
    r = client.post(f"{API}/household-reminders", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "title": "Pay newspaper vendor", "due_date": str(t + timedelta(days=1)),
        "recurrence": "monthly", "notify_days_before": 2})
    assert r.status_code == 201, r.text
    rem = r.json()
    assert service.send_due_reminders(db) == 1
    assert service.send_due_reminders(db) == 0  # once per due date
    db.commit()
    note = db.execute(select(Notification).where(Notification.user_id == world.res_a1.id,
                                                 Notification.category == "household")).scalar_one()
    assert "Pay newspaper vendor" in note.title
    assert db.execute(select(Notification).where(Notification.user_id == world.res_a2.id,
                                                 Notification.category == "household")).first() is None
    r = client.post(f"{API}/household-reminders/{rem['id']}/done", headers=headers(world.res_a1))
    nxt = t + timedelta(days=1)
    m = nxt.month % 12 + 1
    assert r.json()["status"] == "active" and r.json()["due_date"][5:7] == f"{m:02d}"
    assert client.post(f"{API}/household-reminders/{rem['id']}/dismiss",
                       headers=headers(world.res_a2)).status_code == 404


def test_pet_vaccination_reminder(client, db, world):
    due = today(db, world) + timedelta(days=20)
    r = client.post(f"{API}/pets", headers=headers(world.res_b1), json={
        "unit_id": str(world.ub1.id), "pet_type": "dog", "name": "Bruno", "vaccination_due_date": str(due)})
    assert r.status_code == 201, r.text
    rems = client.get(f"{API}/household-reminders", headers=headers(world.res_b1)).json()
    assert [(x["reminder_type"], x["due_date"], x["notes"]) for x in rems] == [("pet_vaccination", str(due), None)]
    client.patch(f"{API}/pets/{r.json()['id']}", headers=headers(world.res_b1),
                 json={"vaccination_due_date": str(due + timedelta(days=5))})
    rems = client.get(f"{API}/household-reminders", headers=headers(world.res_b1)).json()
    assert len(rems) == 1 and rems[0]["due_date"] == str(due + timedelta(days=5))


# ------------------------------------------------------------------ documents
def upload(client, user, unit, title="Rental agreement", doc_type="rental_agreement", visibility="household"):
    return client.post(f"{API}/household-documents", headers=headers(user),
                       data={"unit_id": str(unit.id), "title": title, "doc_type": doc_type,
                             "visibility": visibility},
                       files={"file": ("agreement.pdf", PDF, "application/pdf")})


def test_document_vault_privacy_between_tenant_and_owner(client, db, world):
    r = client.post(f"{API}/tenancies", headers=headers(world.res_a2), json={
        "unit_id": str(world.ua2.id), "full_name": "Tom Tenant", "phone": "+919555555555",
        "lease_start": str(date.today())})
    assert r.status_code == 201, r.text
    tenant = db.execute(select(User).where(User.phone == "+919555555555")).scalar_one()
    # the tenant's household document is private from the (now non-resident) owner
    r = upload(client, tenant, world.ua2)
    assert r.status_code == 201, r.text
    tdoc = r.json()
    assert tdoc["visibility"] == "household"
    # the owner keeps an owner-only document the tenant cannot see
    r = upload(client, world.res_a2, world.ua2, title="Sale deed", doc_type="sale_agreement", visibility="owners")
    assert r.status_code == 201, r.text
    odoc = r.json()
    assert [d["title"] for d in client.get(f"{API}/household-documents", headers=headers(tenant)).json()] == [
        "Rental agreement"]
    assert [d["title"] for d in client.get(f"{API}/household-documents", headers=headers(world.res_a2)).json()] == [
        "Sale deed"]
    assert client.get(f"{API}/household-documents/{tdoc['id']}/download",
                      headers=headers(world.res_a2)).status_code == 404
    assert client.get(f"{API}/household-documents/{odoc['id']}/download", headers=headers(tenant)).status_code == 404
    assert client.get(f"{API}/household-documents/{tdoc['id']}/download", headers=headers(tenant)).status_code == 200
    # a tenant cannot create owner-only documents; neighbours and staff see nothing
    assert upload(client, tenant, world.ua2, visibility="owners").status_code == 403
    assert upload(client, world.res_a1, world.ua2).status_code == 404
    assert client.get(f"{API}/household-documents", headers=headers(world.mgr_a)).json() == []
    # the raw attachment is never served by the generic endpoint, even to building staff
    att_id = db.execute(select(service.HouseholdDocument.attachment_id).where(
        service.HouseholdDocument.id == tdoc["id"])).scalar_one()
    assert client.get(f"{API}/attachments/{att_id}", headers=headers(world.mgr_a)).status_code in (403, 404)


def test_document_title_rejects_id_numbers(client, world):
    r = upload(client, world.res_a1, world.ua1, title="PAN ABCDE1234F copy", doc_type="other")
    assert r.status_code == 422


# ------------------------------------------------------------------ overview
def test_summary_calendar_and_overview(client, db, world):
    t = today(db, world)
    client.post(f"{API}/household-reminders", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "title": "Renew car insurance", "due_date": str(t + timedelta(days=3))})
    cal = client.get(f"{API}/household/calendar", headers=headers(world.res_a1), params={
        "unit_id": str(world.ua1.id), "start": str(t), "end": str(t + timedelta(days=30))}).json()
    assert [(c["type"], c["title"]) for c in cal] == [("reminder", "Renew car insurance")]
    s = client.get(f"{API}/household/summary", headers=headers(world.res_a1),
                   params={"unit_id": str(world.ua1.id)}).json()
    assert s["dues_outstanding"] == "0.00" and "services" in s
    assert client.get(f"{API}/household/summary", headers=headers(world.res_a2),
                      params={"unit_id": str(world.ua1.id)}).status_code == 404
    ov = client.get(f"{API}/household/overview", headers=headers(world.res_a1)).json()
    assert ov[0]["unit_number"] == "A-101" and ov[0]["counts"]["active_reminders"] == 1
    assert db.execute(select(HouseholdReminder)).scalars().first() is not None
