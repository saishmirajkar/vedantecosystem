"""Property management: tickets, SLA, visibility, work orders, approvals, technician workflow, assets, PM, meters."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.modules.notifications.models import Notification
from app.modules.property import assets_service, service
from app.modules.property.models import DefectRecord, ServiceRequest, WorkOrder
from tests.factories import headers

PNG = b"\x89PNG\r\n\x1a\n" + b"1" * 32


def raise_ticket(client, user, unit, title="Kitchen tap leaking", desc="Water dripping from the kitchen tap", **kw):
    r = client.post("/api/v1/service-requests", headers=headers(user),
                    json={"unit_id": str(unit.id), "title": title, "description": desc, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_resident_raises_ticket_with_suggested_category_and_sla(client, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    assert sr["category_code"] == "plumbing"
    assert sr["priority"] == "medium"
    assert sr["status"] == "open"
    assert sr["response_due_at"] and sr["resolution_due_at"]
    assert sr["is_dlp_defect"] is True  # project A is inside its DLP window, plumbing is a DLP category


def test_safety_keywords_force_urgent(client, world):
    sr = raise_ticket(client, world.res_a1, world.ua1, title="Sparks from switch board",
                      desc="Short circuit smell and sparks in the bedroom")
    assert sr["priority"] == "urgent"


def test_ticket_visibility(client, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).status_code == 200
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a2)).status_code == 404
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.mgr_b)).status_code == 404
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.mgr_a)).status_code == 200
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.owner)).status_code == 200
    # Technicians only see tickets linked to their jobs.
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.tech)).status_code == 404
    listing = client.get("/api/v1/service-requests", headers=headers(world.tech)).json()
    assert listing["total"] == 0
    # Raising a ticket for another unit is not possible.
    r = client.post("/api/v1/service-requests", headers=headers(world.res_a1),
                    json={"unit_id": str(world.ua2.id), "title": "x leak", "description": "abc def"})
    assert r.status_code == 404


def test_internal_comments_hidden_from_residents(client, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    client.post(f"/api/v1/service-requests/{sr['id']}/comments", headers=headers(world.mgr_a),
                json={"body": "Vendor quote pending", "is_internal": True})
    client.post(f"/api/v1/service-requests/{sr['id']}/comments", headers=headers(world.mgr_a),
                json={"body": "We will visit tomorrow"})
    res_view = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()
    assert [c["body"] for c in res_view["comments"]] == ["We will visit tomorrow"]
    mgr_view = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.mgr_a)).json()
    assert len(mgr_view["comments"]) == 2
    r = client.post(f"/api/v1/service-requests/{sr['id']}/comments", headers=headers(world.res_a1),
                    json={"body": "sneaky", "is_internal": True})
    assert r.status_code == 403


def _upload(client, user, unit):
    r = client.post("/api/v1/attachments", headers=headers(user), data={"purpose": "work_order_photo",
                                                                        "unit_id": str(unit.id)},
                    files={"file": ("after.png", PNG, "image/png")})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_full_repair_lifecycle_with_visit_otp(client, db, world):
    from app.integrations.notify_channels import MOCK_OUTBOX  # noqa: F401

    sr = raise_ticket(client, world.res_a1, world.ua1)
    r = client.post(f"/api/v1/service-requests/{sr['id']}/transition", headers=headers(world.mgr_a),
                    json={"action": "acknowledge"})
    assert r.json()["status"] == "acknowledged"
    techs = client.get(f"/api/v1/service-requests/{sr['id']}/technicians", headers=headers(world.mgr_a)).json()
    assert techs[0]["name"] == "Tara Tech" and techs[0]["skill_match"]
    r = client.post("/api/v1/work-orders", headers=headers(world.mgr_a), json={
        "service_request_id": sr["id"], "title": "Replace tap washer", "assignee_user_id": str(world.tech.id),
        "estimated_cost": "300"})
    assert r.status_code == 201, r.text
    wo = r.json()
    assert wo["status"] == "assigned"
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()["status"] == \
        "assigned"
    # The assigned technician sees the job and now the ticket; the other technician does not.
    jobs = client.get("/api/v1/technician/jobs", headers=headers(world.tech)).json()
    assert [j["id"] for j in jobs] == [wo["id"]]
    assert client.get("/api/v1/technician/jobs", headers=headers(world.tech2)).json() == []
    assert client.get(f"/api/v1/work-orders/{wo['id']}", headers=headers(world.tech2)).status_code == 404
    assert client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.tech)).status_code == 200
    # Starting an in-unit job needs the resident's visit code.
    r = client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=headers(world.tech), json={})
    assert r.status_code == 422
    assert client.post(f"/api/v1/work-orders/{wo['id']}/visit-otp", headers=headers(world.tech)).status_code == 200
    note = db.execute(select(Notification).where(Notification.user_id == world.res_a1.id,
                                                 Notification.title.like("Visit code%"))
                      .order_by(Notification.created_at.desc())).scalars().first()
    code = note.title.rsplit(": ", 1)[1]
    r = client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=headers(world.tech),
                    json={"visit_otp": "0000" if code != "0000" else "1111"})
    assert r.status_code == 422
    r = client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=headers(world.tech), json={"visit_otp": code})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "in_progress"
    # Completion needs an after photo for in-unit repairs.
    r = client.post(f"/api/v1/work-orders/{wo['id']}/complete", headers=headers(world.tech),
                    json={"completion_notes": "Washer replaced"})
    assert r.status_code == 422
    photo = _upload(client, world.tech, world.ua1)
    r = client.post(f"/api/v1/work-orders/{wo['id']}/complete", headers=headers(world.tech),
                    json={"completion_notes": "Washer replaced", "after_photo_ids": [photo], "actual_cost": "250"})
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/v1/service-requests/{sr['id']}", headers=headers(world.res_a1)).json()
    assert detail["status"] == "resolved"
    assert "actual_cost" not in detail["work_orders"][0]  # residents do not see costs
    # Resident confirms with a rating; manager closes the work order.
    r = client.post(f"/api/v1/service-requests/{sr['id']}/confirm-resolution", headers=headers(world.res_a1),
                    json={"rating": 5, "comment": "Quick fix"})
    assert r.json()["status"] == "closed"
    r = client.post(f"/api/v1/work-orders/{wo['id']}/close", headers=headers(world.mgr_a), json={})
    assert r.json()["status"] == "closed"
    # Technicians cannot close.
    assert client.post(f"/api/v1/work-orders/{wo['id']}/close", headers=headers(world.tech),
                       json={}).status_code in (403, 409)


def test_reopen_and_cancel_rules(client, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    # Resident can cancel an open ticket.
    r = client.post(f"/api/v1/service-requests/{sr['id']}/transition", headers=headers(world.res_a1),
                    json={"action": "cancel", "note": "Fixed it myself"})
    assert r.json()["status"] == "cancelled"
    sr2 = raise_ticket(client, world.res_a1, world.ua1, title="Door hinge loose", desc="Bedroom door hinge broken")
    client.post(f"/api/v1/service-requests/{sr2['id']}/transition", headers=headers(world.mgr_a),
                json={"action": "acknowledge"})
    r = client.post(f"/api/v1/service-requests/{sr2['id']}/transition", headers=headers(world.mgr_a),
                    json={"action": "resolve", "note": "Tightened"})
    assert r.json()["status"] == "resolved"
    # Resident cannot resolve/acknowledge; can reopen.
    assert client.post(f"/api/v1/service-requests/{sr2['id']}/transition", headers=headers(world.res_a1),
                       json={"action": "acknowledge"}).status_code == 403
    r = client.post(f"/api/v1/service-requests/{sr2['id']}/transition", headers=headers(world.res_a1),
                    json={"action": "reopen", "note": "Still loose"})
    assert r.json()["status"] == "reopened" and r.json()["reopen_count"] == 1
    # Neighbour cannot touch it.
    assert client.post(f"/api/v1/service-requests/{sr2['id']}/transition", headers=headers(world.res_a2),
                       json={"action": "cancel"}).status_code == 404


def test_work_order_approval_thresholds(client, db, world):
    h = headers(world.helpdesk_tb)
    # A tower desk user (custom role, no approval authority) creating a 25,000 job in tower B: needs manager approval.
    r = client.post("/api/v1/work-orders", headers=h, json={
        "project_id": str(world.pa.id), "unit_id": str(world.ub1.id), "title": "Replace water heater",
        "estimated_cost": "25000", "assignee_user_id": str(world.tech.id)})
    assert r.status_code == 201, r.text
    wo = r.json()
    assert wo["status"] == "pending_approval" and wo["approval_level"] == "manager"
    # The technician cannot start it.
    assert client.post(f"/api/v1/work-orders/{wo['id']}/start", headers=headers(world.tech),
                       json={}).status_code in (403, 404, 409)
    r = client.post(f"/api/v1/approvals/{wo['approval_id']}/approve", headers=headers(world.mgr_a), json={})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/v1/work-orders/{wo['id']}", headers=headers(world.mgr_a)).json()["status"] == "assigned"
    # A manager creating a 2,00,000 job needs the developer owner's approval (above owner threshold).
    r = client.post("/api/v1/work-orders", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "title": "Lift modernisation", "estimated_cost": "200000"})
    wo2 = r.json()
    assert wo2["status"] == "pending_approval" and wo2["approval_level"] == "owner"
    assert client.post(f"/api/v1/approvals/{wo2['approval_id']}/approve", headers=headers(world.mgr_b),
                       json={}).status_code == 404
    r = client.post(f"/api/v1/approvals/{wo2['approval_id']}/reject", headers=headers(world.owner),
                    json={"note": "Get two more quotes"})
    assert r.status_code == 200
    assert client.get(f"/api/v1/work-orders/{wo2['id']}", headers=headers(world.mgr_a)).json()["status"] == "rejected"
    # A manager's own job between thresholds needs no separate approval.
    r = client.post("/api/v1/work-orders", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "title": "Pump overhaul", "estimated_cost": "50000"})
    assert r.json()["status"] == "open" and r.json()["approval_level"] == "manager"


def test_sla_breach_and_escalation(client, db, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    obj = db.get(ServiceRequest, sr["id"])
    later = obj.resolution_due_at + timedelta(minutes=300)
    counts = service.check_sla(db, now=later)
    assert counts["response_breached"] == 1 and counts["resolution_breached"] == 1
    assert obj.escalation_level == 1  # managers at 0 minutes; the owner only after 1,440
    again = service.check_sla(db, now=later)
    assert again["escalated"] == 0
    service.check_sla(db, now=obj.resolution_due_at + timedelta(minutes=1500))
    assert obj.escalation_level == 2
    owner_notes = db.execute(select(Notification).where(Notification.user_id == world.owner.id,
                                                        Notification.title.like("SLA breach L2%"))).scalars().all()
    assert owner_notes
    notes = db.execute(select(Notification).where(Notification.user_id == world.mgr_a.id,
                                                  Notification.title.like("SLA breach%"))).scalars().all()
    assert notes


def test_auto_close_resolved(client, db, world):
    sr = raise_ticket(client, world.res_a1, world.ua1)
    client.post(f"/api/v1/service-requests/{sr['id']}/transition", headers=headers(world.mgr_a),
                json={"action": "acknowledge"})
    client.post(f"/api/v1/service-requests/{sr['id']}/transition", headers=headers(world.mgr_a),
                json={"action": "resolve"})
    obj = db.get(ServiceRequest, sr["id"])
    assert service.auto_close_resolved(db, now=obj.resolved_at + timedelta(days=4)) == 1
    assert obj.status == "closed"


def test_dlp_defect_record_and_repeat(client, db, world):
    raise_ticket(client, world.res_a1, world.ua1, title="Wall crack", desc="Crack in living room wall",
                 category_code="civil")
    raise_ticket(client, world.res_a1, world.ua1, title="Another crack", desc="New crack near window",
                 category_code="civil")
    defects = db.execute(select(DefectRecord).where(DefectRecord.unit_id == world.ua1.id)
                         .order_by(DefectRecord.created_at)).scalars().all()
    assert len(defects) == 2 and defects[1].is_repeat
    r = client.get("/api/v1/defects", headers=headers(world.owner))
    assert r.json()["total"] == 2
    assert client.get("/api/v1/defects", headers=headers(world.res_a1)).status_code == 403
    r = client.patch(f"/api/v1/defects/{defects[0].id}", headers=headers(world.mgr_a),
                     json={"status": "resolved", "root_cause": "Shrinkage", "resolution": "Filled and painted"})
    assert r.status_code == 200 and r.json()["resolved_at"]


def test_assets_downtime_and_pm_generation(client, db, world):
    h = headers(world.mgr_a)
    r = client.post("/api/v1/assets", headers=h, json={
        "project_id": str(world.pa.id), "tower_id": str(world.ta.id), "category_code": "lift", "code": "LIFT-A1",
        "name": "Tower A Lift 1", "criticality": "critical"})
    assert r.status_code == 201, r.text
    asset = r.json()
    assert client.post("/api/v1/assets", headers=h, json={
        "project_id": str(world.pa.id), "category_code": "lift", "code": "LIFT-A1", "name": "dup"}).status_code == 409
    assert client.get(f"/api/v1/assets/{asset['id']}", headers=headers(world.mgr_b)).status_code == 404
    r = client.post(f"/api/v1/assets/{asset['id']}/downtime", headers=headers(world.tech),
                    json={"reason": "Door sensor fault"})
    assert r.status_code == 201
    log = r.json()
    assert client.get(f"/api/v1/assets/{asset['id']}", headers=h).json()["status"] == "down"
    client.post(f"/api/v1/asset-downtime/{log['id']}/end", headers=headers(world.tech))
    assert client.get(f"/api/v1/assets/{asset['id']}", headers=h).json()["status"] == "operational"
    today = date.today()
    r = client.post("/api/v1/pm-schedules", headers=h, json={
        "asset_id": asset["id"], "title": "Monthly lift service", "frequency": "monthly",
        "next_due_date": str(today - timedelta(days=40)), "checklist": ["Brakes", "Door sensors"],
        "default_assignee_id": str(world.tech.id)})
    assert r.status_code == 201, r.text
    first = assets_service.generate_pm_work_orders(db, today, world.pa.id)
    assert first["created"] == 2  # one missed occurrence and the current one
    assert assets_service.generate_pm_work_orders(db, today, world.pa.id)["created"] == 0
    wos = db.execute(select(WorkOrder).where(WorkOrder.source == "pm")).scalars().all()
    assert {w.status for w in wos} == {"assigned"}
    assert len(wos[0].checklist) == 2
    # PM work on common assets starts without a visit code.
    r = client.post(f"/api/v1/work-orders/{wos[0].id}/start", headers=headers(world.tech), json={})
    assert r.status_code == 200, r.text


def test_meter_readings_anomaly(client, world):
    h = headers(world.tech)
    base = datetime(2026, 1, 1, 9, 0)
    values = [1000, 1010, 1021, 1030, 1041, 1200]
    out = []
    for i, v in enumerate(values):
        r = client.post("/api/v1/meter-readings", headers=h, json={
            "project_id": str(world.pa.id), "meter_type": "water", "meter_ref": "WTR-MAIN",
            "reading_value": str(v), "reading_at": (base + timedelta(days=i)).isoformat() + "+00:00"})
        assert r.status_code == 201, r.text
        out.append(r.json())
    assert out[-1]["is_anomaly"] is True and Decimal(out[-1]["consumption"]) == Decimal("159")
    assert not any(o["is_anomaly"] for o in out[:-1])
    r = client.post("/api/v1/meter-readings", headers=h, json={
        "project_id": str(world.pa.id), "meter_type": "water", "meter_ref": "WTR-MAIN", "reading_value": "900",
        "reading_at": (base + timedelta(days=7)).isoformat() + "+00:00"})
    assert r.json()["is_anomaly"] and "lower" in r.json()["anomaly_reason"]
    assert client.post("/api/v1/meter-readings", headers=headers(world.res_a1), json={
        "project_id": str(world.pa.id), "meter_type": "water", "meter_ref": "X", "reading_value": "1"}
    ).status_code in (403, 404)


def test_inspection_with_issue_creates_work_order(client, world):
    h = headers(world.mgr_a)
    r = client.post("/api/v1/inspections", headers=h, json={
        "project_id": str(world.pa.id), "unit_id": str(world.ua2.id), "inspection_type": "move_in",
        "title": "Move-in inspection", "scheduled_date": str(date.today()), "checklist": ["Doors", "Taps"]})
    assert r.status_code == 201, r.text
    insp = r.json()
    r = client.post(f"/api/v1/inspections/{insp['id']}/items", headers=h, json={
        "item": "Taps", "result": "issue", "notes": "Bathroom tap loose", "create_work_order": True})
    assert r.status_code == 200, r.text
    item = next(i for i in r.json()["items"] if i["item"] == "Taps")
    assert item["work_order_id"]
    r = client.post(f"/api/v1/inspections/{insp['id']}/complete", headers=h, json={})
    assert r.json()["status"] == "completed" and "1 issue" in r.json()["summary"]
