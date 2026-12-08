"""Concierge: catalog, dynamic-field validation, fixed-price confirmation, quotes bound to params_hash, billing on
fulfilment (pass-through vs taxed), cancellation rules, privacy, SLA escalation."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.utils import utcnow
from app.modules.billing.models import InvoiceLine, UnitAccount
from app.modules.concierge import service
from app.modules.concierge.models import ConciergeRequest
from app.modules.notifications.models import Notification
from tests.factories import headers

API = "/api/v1/concierge"
D = Decimal


def balance(db, unit):
    return db.execute(select(UnitAccount.balance).where(UnitAccount.unit_id == unit.id)).scalar_one_or_none() or D(0)


def types(client, user, world):
    r = client.get(f"{API}/services", headers=headers(user), params={"project_id": str(world.pa.id)})
    assert r.status_code == 200, r.text
    return {t["code"]: t for t in r.json()}


def submit(client, user, unit, t, details, **kw):
    return client.post(f"{API}/requests", headers=headers(user), json={
        "unit_id": str(unit.id), "request_type_id": t["id"], "details": details, **kw})


TRAVEL = {"from_city": "Pune", "to_city": "Goa", "travel_date": "2027-01-15", "travellers": 2, "mode": "train"}


def test_catalog_and_detail_validation(client, world):
    t = types(client, world.res_a1, world)
    assert {"travel_booking", "courier_pickup", "restaurant_reservation"} <= set(t)
    assert D(t["courier_pickup"]["price_estimate"]) == D("177.00")  # 150 + 18%
    assert client.get(f"{API}/services", headers=headers(world.res_x1),
                      params={"project_id": str(world.pa.id)}).status_code == 404
    bad = dict(TRAVEL, mode="rocket")
    assert submit(client, world.res_a1, world.ua1, t["travel_booking"], bad).status_code == 422
    missing = {k: v for k, v in TRAVEL.items() if k != "to_city"}
    assert submit(client, world.res_a1, world.ua1, t["travel_booking"], missing).status_code == 422
    extra = dict(TRAVEL, card_number="4111")
    assert submit(client, world.res_a1, world.ua1, t["travel_booking"], extra).status_code == 422
    assert submit(client, world.res_a1, world.ua2, t["travel_booking"], TRAVEL).status_code in (403, 404)
    # residents cannot add services; project-scoped managers cannot add company-wide ones
    body = {"code": "pet_sitting", "name": "Pet sitting", "pricing_model": "quote"}
    assert client.post(f"{API}/services", headers=headers(world.res_a1), json=body).status_code == 403
    assert client.post(f"{API}/services", headers=headers(world.mgr_a), json=body).status_code == 403
    r = client.post(f"{API}/services", headers=headers(world.mgr_a), json=dict(body, project_id=str(world.pa.id)))
    assert r.status_code == 201, r.text
    assert "pet_sitting" in types(client, world.res_a1, world)
    other = client.get(f"{API}/services", headers=headers(world.res_x1), params={"project_id": str(world.pb.id)})
    assert "pet_sitting" not in {x["code"] for x in other.json()}


def test_fixed_price_confirmation_and_billing_on_fulfilment(client, db, world):
    courier = types(client, world.res_a1, world)["courier_pickup"]
    r = submit(client, world.res_a1, world.ua1, courier, {"destination": "Delhi"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "fee_mismatch"
    r = submit(client, world.res_a1, world.ua1, courier, {"destination": "Delhi"}, expected_fee="177")
    assert r.status_code == 201, r.text
    req = r.json()
    assert req["number"].startswith("CR-ALPHA") and req["status"] == "submitted"
    assert db.execute(select(Notification).where(Notification.user_id == world.desk.id,
                                                 Notification.category == "concierge")).first()
    url = f"{API}/requests/{req['id']}"
    assert client.post(f"{url}/acknowledge", headers=headers(world.res_a1), json={}).status_code == 403
    assert client.post(f"{url}/acknowledge", headers=headers(world.desk), json={}).status_code == 200
    assert client.post(f"{url}/start", headers=headers(world.desk), json={}).json()["status"] == "in_progress"
    assert balance(db, world.ua1) == D(0)
    r = client.post(f"{url}/fulfil", headers=headers(world.desk), json={"fulfilment_reference": "AWB123"})
    assert r.status_code == 200 and r.json()["status"] == "fulfilled" and r.json()["charged"] is True
    assert balance(db, world.ua1) == D("177.00")
    r = client.post(f"{url}/confirm", headers=headers(world.res_a1), json={"rating": 5})
    assert r.status_code == 200 and r.json()["status"] == "completed"
    assert balance(db, world.ua1) == D("177.00")


def test_quote_flow_pass_through_tax_and_hash_binding(client, db, world):
    travel = types(client, world.res_a1, world)["travel_booking"]
    req = submit(client, world.res_a1, world.ua1, travel, TRAVEL).json()
    url = f"{API}/requests/{req['id']}"
    # cannot start a quote-priced request before a quote is accepted
    assert client.post(f"{url}/start", headers=headers(world.desk), json={}).status_code == 409
    q1 = client.post(f"{url}/quotes", headers=headers(world.desk), json={
        "amount": "5000", "scope_description": "2 x 3AC Pune-Goa, 15 Jan"}).json()
    # pass-through: no tax on the fare, 18% on the 250 service fee
    assert D(q1["tax_amount"]) == D("45.00") and D(q1["total"]) == D("5295.00")
    q2 = client.post(f"{url}/quotes", headers=headers(world.desk), json={
        "amount": "5600", "scope_description": "2 x 2AC Pune-Goa, 15 Jan"}).json()
    assert q2["version"] == 2
    # the old quote was superseded; staff cannot accept on the resident's behalf; a stale hash is refused
    assert client.post(f"{API}/quotes/{q1['id']}/accept", headers=headers(world.res_a1),
                       json={"params_hash": q1["params_hash"]}).status_code == 409
    assert client.post(f"{API}/quotes/{q2['id']}/accept", headers=headers(world.desk),
                       json={"params_hash": q2["params_hash"]}).status_code == 403
    assert client.post(f"{API}/quotes/{q2['id']}/accept", headers=headers(world.res_a1),
                       json={"expected_total": "5295"}).status_code == 409
    r = client.post(f"{API}/quotes/{q2['id']}/accept", headers=headers(world.res_a1),
                    json={"params_hash": q2["params_hash"]})
    assert r.status_code == 200 and r.json()["status"] == "accepted"
    assert client.post(f"{url}/start", headers=headers(world.desk), json={}).status_code == 200
    assert client.post(f"{url}/fulfil", headers=headers(world.desk), json={"fulfilment_reference": "PNR1"}
                       ).status_code == 200
    assert balance(db, world.ua1) == D(q2["total"])
    lines = db.execute(select(InvoiceLine.source_type, InvoiceLine.tax_amount).where(
        InvoiceLine.source_id == req["id"]).order_by(InvoiceLine.source_type)).all()
    assert lines == [("concierge_request", D("0.00")), ("concierge_service_fee", D("45.00"))]


def test_cancellation_and_decline_rules(client, db, world):
    t = types(client, world.res_a1, world)["restaurant_reservation"]
    details = {"restaurant": "Thai", "guests": 4, "time": "2027-01-10T20:00:00+05:30"}
    req = submit(client, world.res_a1, world.ua1, t, details).json()
    url = f"{API}/requests/{req['id']}"
    client.post(f"{url}/start", headers=headers(world.desk), json={})
    r = client.post(f"{url}/cancel", headers=headers(world.res_a1), json={})
    assert r.status_code == 409  # work has started
    req2 = submit(client, world.res_a1, world.ua1, t, details).json()
    assert client.post(f"{API}/requests/{req2['id']}/cancel", headers=headers(world.res_a1),
                       json={}).json()["status"] == "cancelled"
    req3 = submit(client, world.res_a1, world.ua1, t, details).json()
    assert client.post(f"{API}/requests/{req3['id']}/decline", headers=headers(world.desk),
                       json={}).status_code == 422
    r = client.post(f"{API}/requests/{req3['id']}/decline", headers=headers(world.desk),
                    json={"note": "Fully booked"})
    assert r.status_code == 200 and r.json()["decline_reason"] == "Fully booked"
    assert balance(db, world.ua1) == D(0)  # free service, nothing billed


def test_request_privacy(client, db, world):
    t = types(client, world.res_a1, world)["gift_delivery"]
    req = submit(client, world.res_a1, world.ua1, t, {"deliver_on": "2027-02-14", "occasion": "Anniversary"}).json()
    assert client.get(f"{API}/requests/{req['id']}", headers=headers(world.res_a2)).status_code == 404
    assert client.get(f"{API}/requests/{req['id']}", headers=headers(world.mgr_b)).status_code == 404
    assert client.get(f"{API}/requests/{req['id']}", headers=headers(world.tech)).status_code == 404
    staff_view = client.get(f"{API}/requests/{req['id']}", headers=headers(world.desk)).json()
    resident_view = client.get(f"{API}/requests/{req['id']}", headers=headers(world.res_a1)).json()
    assert "assigned_to" in staff_view and "assigned_to" not in resident_view
    assert client.get(f"{API}/requests", headers=headers(world.res_a2)).json()["total"] == 0
    assert client.get(f"{API}/partners", headers=headers(world.res_a1)).status_code == 403


def test_sla_escalation_once(client, db, world):
    t = types(client, world.res_a1, world)["general_assistance"]
    req = submit(client, world.res_a1, world.ua1, t, {"description": "Find a tailor nearby"}).json()
    db.get(ConciergeRequest, req["id"]).due_at = utcnow() - timedelta(minutes=1)
    db.commit()
    assert service.check_sla(db) == 1
    assert service.check_sla(db) == 0
    db.commit()
    assert db.execute(select(Notification).where(Notification.user_id == world.mgr_a.id,
                                                 Notification.title.like("Concierge SLA breached%"))).first()
