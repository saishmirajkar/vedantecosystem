"""Community: amenity bookings (overlap, fees, cancellation), visitor passes & gate, walk-in approval, notices,
polls, events, incidents, scope isolation."""

from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.utils import local_today, tz
from app.modules.billing.models import Invoice, UnitAccount
from app.modules.community import gate_service
from app.modules.community.models import GateEntry
from app.modules.notifications.models import Notification
from app.modules.platform_core.service import project_timezone
from tests.factories import headers

API = "/api/v1"
D = Decimal


def slot(db, project, hour: int, days: int = 1, minutes: int = 60):
    zone = tz(project_timezone(db, project))
    day = local_today(str(zone)) + timedelta(days=days)
    start = datetime.combine(day, time(hour, 0), tzinfo=zone)
    return start.isoformat(), (start + timedelta(minutes=minutes)).isoformat()


def balance(db, unit):
    return db.execute(select(UnitAccount.balance).where(UnitAccount.unit_id == unit.id)).scalar_one_or_none() or D(0)


@pytest.fixture()
def clubhouse(client, world):
    r = client.post(f"{API}/amenities", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "name": "Party Hall", "amenity_type": "party_hall", "booking_mode": "exclusive",
        "slot_minutes": 60, "open_time": "08:00", "close_time": "22:00", "fee": "500", "cancellation_hours": 24,
        "max_bookings_per_unit": 3, "limit_period": "week"})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture()
def gym(client, world):
    r = client.post(f"{API}/amenities", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "name": "Gym", "amenity_type": "gym", "booking_mode": "shared",
        "capacity": 3, "slot_minutes": 60, "open_time": "06:00", "close_time": "22:00"})
    assert r.status_code == 201, r.text
    return r.json()


def book(client, user, amenity, unit, start, end, **kw):
    return client.post(f"{API}/amenity-bookings", headers=headers(user), json={
        "amenity_id": amenity["id"], "unit_id": str(unit.id), "starts_at": start, "ends_at": end, **kw})


# ------------------------------------------------------------------ amenities
def test_amenity_management_requires_permission(client, world):
    body = {"project_id": str(world.pa.id), "name": "Pool", "amenity_type": "pool"}
    assert client.post(f"{API}/amenities", headers=headers(world.res_a1), json=body).status_code == 403
    assert client.post(f"{API}/amenities", headers=headers(world.mgr_b), json=body).status_code == 404


def test_paid_booking_requires_fee_confirmation_and_bills_ledger(client, db, world, clubhouse):
    s, e = slot(db, world.pa, 10)
    r = book(client, world.res_a1, clubhouse, world.ua1, s, e)
    assert r.status_code == 409 and r.json()["error"]["code"] == "fee_mismatch"
    r = book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="400")
    assert r.status_code == 409
    r = book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="500")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["status"] == "confirmed" and D(b["fee"]) == D("500")
    # amenity_booking carries 18% tax -> 590 billed on an ad-hoc invoice
    assert balance(db, world.ua1) == D("590.00")
    inv = db.execute(select(Invoice).where(Invoice.unit_id == world.ua1.id)).scalar_one()
    assert inv.invoice_type == "adhoc"


def test_exclusive_overlap_blocked(client, db, world, clubhouse):
    s, e = slot(db, world.pa, 14, minutes=120)
    assert book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="1000").status_code == 201
    s2, e2 = slot(db, world.pa, 15)
    r = book(client, world.res_a2, clubhouse, world.ua2, s2, e2, expected_fee="500")
    assert r.status_code == 409
    assert balance(db, world.ua2) == D(0)  # nothing billed for the failed attempt
    avail = client.get(f"{API}/amenities/{clubhouse['id']}/availability", headers=headers(world.res_a2),
                       params={"date": s[:10]}).json()
    taken = [x for x in avail["slots"] if not x["available"]]
    assert len(taken) == 2


def test_booking_validation(client, db, world, clubhouse):
    s, e = slot(db, world.pa, 21, minutes=120)  # runs past closing time
    assert book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="1000").status_code == 422
    s, e = slot(db, world.pa, 10, days=60)  # beyond advance window
    assert book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="500").status_code == 422
    s, e = slot(db, world.pa, 10, minutes=45)  # not a whole slot
    assert book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="375").status_code == 422
    # neighbour cannot book on someone else's unit; other project cannot see the amenity at all
    s, e = slot(db, world.pa, 10)
    assert book(client, world.res_a2, clubhouse, world.ua1, s, e, expected_fee="500").status_code in (403, 404)
    assert book(client, world.res_x1, clubhouse, world.ux1, s, e, expected_fee="500").status_code == 404


def test_shared_capacity(client, db, world, gym):
    s, e = slot(db, world.pa, 7)
    assert book(client, world.res_a1, gym, world.ua1, s, e, participants=2).status_code == 201
    assert book(client, world.res_a2, gym, world.ua2, s, e, participants=2).status_code == 409
    assert book(client, world.res_a2, gym, world.ua2, s, e, participants=1).status_code == 201


def test_cancellation_refund_window(client, db, world, clubhouse):
    # far enough ahead -> fee reversed
    s, e = slot(db, world.pa, 10, days=3)
    b = book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="500").json()
    assert balance(db, world.ua1) == D("590.00")
    r = client.post(f"{API}/amenity-bookings/{b['id']}/cancel", headers=headers(world.res_a1), json={})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert balance(db, world.ua1) == D("0.00")
    # the slot is free again
    assert book(client, world.res_a2, clubhouse, world.ua2, s, e, expected_fee="500").status_code == 201


def test_late_resident_cancellation_keeps_fee_but_manager_cancel_refunds(client, db, world, clubhouse):
    zone = tz(project_timezone(db, world.pa))
    now_local = datetime.now(zone)
    start = (now_local + timedelta(hours=3)).replace(minute=0, second=0, microsecond=0)
    if not (time(8) <= start.time() and (start + timedelta(hours=1)).time() <= time(22)) or start.date() != (
            start + timedelta(hours=1)).date():
        pytest.skip("No same-day slot inside opening hours at this time of day")
    s, e = start.isoformat(), (start + timedelta(hours=1)).isoformat()
    b = book(client, world.res_a1, clubhouse, world.ua1, s, e, expected_fee="500").json()
    client.post(f"{API}/amenity-bookings/{b['id']}/cancel", headers=headers(world.res_a1), json={})
    assert balance(db, world.ua1) == D("590.00")  # inside the 24h window: fee kept
    b2 = book(client, world.res_a2, clubhouse, world.ua2, s, e, expected_fee="500").json()
    r = client.post(f"{API}/amenity-bookings/{b2['id']}/cancel", headers=headers(world.mgr_a),
                    json={"reason": "Maintenance"})
    assert r.status_code == 200
    assert balance(db, world.ua2) == D("0.00")


def test_booking_requiring_approval(client, db, world):
    r = client.post(f"{API}/amenities", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "name": "Terrace", "amenity_type": "terrace", "fee": "1000",
        "requires_approval": True})
    amenity = r.json()
    s, e = slot(db, world.pa, 18)
    b = book(client, world.res_a1, amenity, world.ua1, s, e, expected_fee="1000").json()
    assert b["status"] == "pending_approval" and b["approval_id"]
    assert balance(db, world.ua1) == D(0)  # not billed until approved
    r = client.post(f"/api/v1/approvals/{b['approval_id']}/approve", headers=headers(world.mgr_a), json={})
    assert r.status_code == 200, r.text
    detail = client.get(f"{API}/amenity-bookings", headers=headers(world.res_a1)).json()["items"][0]
    assert detail["status"] == "confirmed"
    assert balance(db, world.ua1) == D("1180.00")


def test_booking_list_scoped(client, db, world, gym):
    s, e = slot(db, world.pa, 8)
    book(client, world.res_a1, gym, world.ua1, s, e)
    assert client.get(f"{API}/amenity-bookings", headers=headers(world.res_a1)).json()["total"] == 1
    assert client.get(f"{API}/amenity-bookings", headers=headers(world.res_a2)).json()["total"] == 0
    assert client.get(f"{API}/amenity-bookings", headers=headers(world.mgr_a)).json()["total"] == 1
    assert client.get(f"{API}/amenity-bookings", headers=headers(world.mgr_b)).json()["total"] == 0


# ------------------------------------------------------------------ visitors & gate
def test_visitor_pass_verify_and_entry(client, db, world):
    r = client.post(f"{API}/visitor-passes", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "guest_name": "Gita Guest", "guest_phone": "+919555555555"})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["code"] and len(p["code"]) == 6 and p["token"]
    # a neighbour cannot see the pass; the guard verifies it with phone masked
    assert client.get(f"{API}/visitor-passes/{p['id']}", headers=headers(world.res_a2)).status_code == 404
    v = client.post(f"{API}/gate/verify", headers=headers(world.guard),
                    json={"project_id": str(world.pa.id), "code": p["code"]}).json()
    assert v["valid"] is True and v["pass"]["unit_number"] == "A-101"
    assert v["pass"]["guest_phone"] != "+919555555555" and v["pass"]["code"] is None
    # residents cannot run the gate; another project's guard cannot either
    assert client.post(f"{API}/gate/verify", headers=headers(world.res_a1),
                       json={"project_id": str(world.pa.id), "code": p["code"]}).status_code in (403, 404)
    r = client.post(f"{API}/gate/entries", headers=headers(world.guard),
                    json={"project_id": str(world.pa.id), "code": p["code"], "expected_minutes": 60})
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry["approval_status"] == "pre_approved" and entry["entered_at"]
    # single-use pass is consumed
    v = client.post(f"{API}/gate/verify", headers=headers(world.guard),
                    json={"project_id": str(world.pa.id), "code": p["code"]}).json()
    assert v["valid"] is False
    assert db.execute(select(Notification).where(Notification.user_id == world.res_a1.id,
                                                 Notification.category == "visitor")).first() is not None
    # exit
    assert client.post(f"{API}/gate/entries/{entry['id']}/exit", headers=headers(world.guard)).status_code == 200
    # resident sees their own log, neighbour does not
    assert client.get(f"{API}/gate/entries", headers=headers(world.res_a1)).json()["total"] == 1
    assert client.get(f"{API}/gate/entries", headers=headers(world.res_a2)).json()["total"] == 0


def test_walk_in_approval_by_resident_only(client, db, world):
    r = client.post(f"{API}/gate/entries", headers=headers(world.guard), json={
        "project_id": str(world.pa.id), "unit_id": str(world.ua1.id), "visitor_name": "Plumber Pete",
        "purpose": "Repair"})
    assert r.status_code == 201, r.text
    entry = r.json()
    assert entry["approval_status"] == "pending" and entry["entered_at"] is None
    url = f"{API}/gate/entries/{entry['id']}/decision"
    assert client.post(url, headers=headers(world.res_a2), json={"approve": True}).status_code == 404
    assert client.post(url, headers=headers(world.guard), json={"approve": True}).status_code == 403
    r = client.post(url, headers=headers(world.res_a1), json={"approve": True})
    assert r.status_code == 200 and r.json()["approval_status"] == "approved" and r.json()["entered_at"]
    assert client.post(url, headers=headers(world.res_a1), json={"approve": False}).status_code == 409


def test_phone_decision_and_timeout(client, db, world):
    entry = client.post(f"{API}/gate/entries", headers=headers(world.guard), json={
        "project_id": str(world.pa.id), "unit_id": str(world.ua2.id), "visitor_name": "Cousin Carl"}).json()
    e = db.get(GateEntry, entry["id"])
    e.approval_requested_at = e.approval_requested_at - timedelta(minutes=30)
    db.commit()
    assert gate_service.expire_pending_walkins(db) == 1
    db.commit()
    url = f"{API}/gate/entries/{entry['id']}"
    assert client.post(f"{url}/decision", headers=headers(world.res_a2), json={"approve": True}).status_code == 409
    r = client.post(f"{url}/phone-decision", headers=headers(world.guard), json={"approve": True, "note": "called"})
    assert r.status_code == 200 and r.json()["approval_status"] == "phone_approved"


def test_leave_at_gate_parcel(client, db, world):
    entry = client.post(f"{API}/gate/entries", headers=headers(world.guard), json={
        "project_id": str(world.pa.id), "unit_id": str(world.ub1.id), "visitor_name": "Courier",
        "company_name": "QuickShip", "leave_at_gate": True}).json()
    assert entry["approval_status"] == "not_required"
    active = client.get(f"{API}/gate/active", headers=headers(world.guard), params={"project_id": str(world.pa.id)})
    assert any(x["id"] == entry["id"] for x in active.json())
    assert client.post(f"{API}/gate/entries/{entry['id']}/collected",
                       headers=headers(world.res_a1)).status_code == 404
    r = client.post(f"{API}/gate/entries/{entry['id']}/collected", headers=headers(world.res_b1))
    assert r.status_code == 200 and r.json()["collected_at"]


def test_visitor_data_anonymised_after_retention(client, db, world):
    entry = client.post(f"{API}/gate/entries", headers=headers(world.guard), json={
        "project_id": str(world.pa.id), "unit_id": str(world.ua1.id), "visitor_name": "Old Visitor",
        "visitor_phone": "+919000000099"}).json()
    e = db.get(GateEntry, entry["id"])
    e.created_at = e.created_at - timedelta(days=400)
    db.commit()
    assert gate_service.anonymise_visitor_data(db) >= 1
    db.refresh(e)
    assert e.visitor_name == "(removed)" and e.visitor_phone is None and e.anonymised_at


# ------------------------------------------------------------------ notices
def test_notice_audience_and_scope(client, db, world):
    h = headers(world.mgr_a)
    r = client.post(f"{API}/notices", headers=h, json={
        "project_id": str(world.pa.id), "title": "Tower B water shutdown", "body": "Tank cleaning on Sunday",
        "audience": {"scope": "towers", "tower_ids": [str(world.tb.id)]}})
    assert r.status_code == 201, r.text
    n = r.json()
    assert n["recipients_count"] == 1
    titles = lambda u: [x["title"] for x in client.get(f"{API}/notices", headers=headers(u)).json()]  # noqa: E731
    assert "Tower B water shutdown" in titles(world.res_b1)
    assert "Tower B water shutdown" not in titles(world.res_a1)
    assert "Tower B water shutdown" not in titles(world.res_x1)
    assert client.post(f"{API}/notices/{n['id']}/read", headers=headers(world.res_a1)).status_code == 404
    assert client.post(f"{API}/notices/{n['id']}/read", headers=headers(world.res_b1)).status_code == 204
    assert client.post(f"{API}/notices/{n['id']}/read", headers=headers(world.res_b1)).status_code == 204
    stats = client.get(f"{API}/notices/{n['id']}/reads", headers=h).json()
    assert stats["reads"] == 1 and stats["read_rate"] == 100.0
    # residents cannot publish; another project's manager cannot see it
    assert client.post(f"{API}/notices", headers=headers(world.res_a1), json={
        "project_id": str(world.pa.id), "title": "Hello", "body": "World"}).status_code == 403
    assert client.get(f"{API}/notices/{n['id']}/reads", headers=headers(world.mgr_b)).status_code == 404


def test_scheduled_notice_published_by_job(client, db, world):
    from app.modules.community import service

    future = (datetime.now(tz("UTC")) + timedelta(hours=2)).isoformat()
    n = client.post(f"{API}/notices", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "title": "Diwali party", "body": "Join us", "publish_at": future}).json()
    assert n["status"] == "scheduled"
    assert "Diwali party" not in [x["title"] for x in client.get(f"{API}/notices", headers=headers(world.res_a1)).json()]
    from app.modules.community.models import Notice

    db.get(Notice, n["id"]).publish_at = datetime.now(tz("UTC")) - timedelta(minutes=1)
    db.commit()
    assert service.publish_due_notices(db) == 1
    db.commit()
    assert "Diwali party" in [x["title"] for x in client.get(f"{API}/notices", headers=headers(world.res_a1)).json()]


# ------------------------------------------------------------------ polls
def _poll(client, world, **kw):
    closes = (datetime.now(tz("UTC")) + timedelta(days=3)).isoformat()
    r = client.post(f"{API}/polls", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "title": "Repaint the lobby?", "options": ["Yes", "No"],
        "closes_at": closes, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def test_poll_voting_rules(client, db, world):
    p = _poll(client, world)
    yes = p["options"][0]["id"]
    url = f"{API}/polls/{p['poll_id']}/vote"
    assert client.post(url, headers=headers(world.res_a1), json={"option_ids": [yes]}).status_code == 201
    assert client.post(url, headers=headers(world.res_a1), json={"option_ids": [yes]}).status_code == 409
    # single choice
    assert client.post(url, headers=headers(world.res_a2),
                       json={"option_ids": [o["id"] for o in p["options"]]}).status_code == 422
    # other project cannot see the poll; staff cannot vote
    assert client.post(url, headers=headers(world.res_x1), json={"option_ids": [yes]}).status_code == 404
    assert client.post(url, headers=headers(world.mgr_a), json={"option_ids": [yes]}).status_code == 403
    # results hidden from residents until close (after_close), visible to staff
    assert client.get(f"{API}/polls/{p['poll_id']}/results", headers=headers(world.res_a1)).json()["results"] is None
    staff = client.get(f"{API}/polls/{p['poll_id']}/results", headers=headers(world.mgr_a)).json()
    assert staff["results"]["ballots"] == 1 and staff["results"]["counts"][yes] == 1
    assert client.post(f"{API}/polls/{p['poll_id']}/close", headers=headers(world.mgr_a)).status_code == 200
    res = client.get(f"{API}/polls/{p['poll_id']}/results", headers=headers(world.res_a1)).json()
    assert res["status"] == "closed" and res["results"]["counts"][yes] == 1 and res["has_voted"] is True
    assert client.post(url, headers=headers(world.res_a2), json={"option_ids": [yes]}).status_code == 409


def test_poll_unit_basis_shared_by_co_residents(client, db, world):
    # add a second household member with a login on A-101; the unit votes once whoever casts it
    from app.modules.platform_core import occupancy_service as occ
    from app.modules.platform_core.models import Household, User
    from app.modules.platform_core.schemas import HouseholdMemberIn
    from tests.factories import ctx_for

    p = _poll(client, world)
    yes = p["options"][0]["id"]
    hh = db.execute(select(Household).where(Household.unit_id == world.ua1.id,
                                            Household.active_to.is_(None))).scalar_one()
    m, _ = occ.add_member(db, ctx_for(db, world.res_a1), hh.id, HouseholdMemberIn(
        full_name="Ria Member", email="ria@example.com", relation="child", create_login=True))
    member = db.get(User, m.user_id)
    db.commit()
    url = f"{API}/polls/{p['poll_id']}/vote"
    assert client.post(url, headers=headers(world.res_a1), json={"option_ids": [yes]}).status_code == 201
    assert client.post(url, headers=headers(member), json={"option_ids": [yes]}).status_code == 409


# ------------------------------------------------------------------ events
def test_event_rsvp_capacity_and_fee(client, db, world):
    starts = datetime.now(tz("UTC")) + timedelta(days=5)
    r = client.post(f"{API}/events", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "title": "Movie night", "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(hours=3)).isoformat(), "capacity": 3, "fee": "100"})
    assert r.status_code == 201, r.text
    ev = r.json()
    url = f"{API}/events/{ev['id']}/rsvp"
    assert client.post(url, headers=headers(world.res_a1),
                       json={"unit_id": str(world.ua1.id), "attendees": 2}).status_code == 409  # fee unconfirmed
    r = client.post(url, headers=headers(world.res_a1),
                    json={"unit_id": str(world.ua1.id), "attendees": 2, "expected_fee": "200"})
    assert r.status_code == 200, r.text
    assert r.json()["charged"] is True
    assert balance(db, world.ua1) == D("200.00")  # misc carries no default tax
    assert client.post(url, headers=headers(world.res_a2),
                       json={"unit_id": str(world.ua2.id), "attendees": 2, "expected_fee": "200"}).status_code == 409
    assert client.post(url, headers=headers(world.res_a2),
                       json={"unit_id": str(world.ua2.id), "attendees": 1, "expected_fee": "100"}).status_code == 200
    assert client.post(f"{API}/events/{ev['id']}/cancel", headers=headers(world.mgr_a)).status_code == 200
    assert balance(db, world.ua1) == D("0.00") and balance(db, world.ua2) == D("0.00")


# ------------------------------------------------------------------ incidents
def test_incident_alert_and_handling(client, db, world):
    r = client.post(f"{API}/incidents", headers=headers(world.res_a1), json={
        "project_id": str(world.pa.id), "unit_id": str(world.ua1.id), "incident_type": "alert",
        "description": "Smoke in the corridor", "location": "Tower A, floor 1"})
    assert r.status_code == 201, r.text
    inc = r.json()
    assert inc["is_alert"] and inc["severity"] == "critical" and inc["number"].startswith("INC-")
    guard_note = db.execute(select(Notification).where(Notification.user_id == world.guard.id,
                                                       Notification.category == "incident")).scalar_one()
    assert guard_note.priority == "urgent"
    assert client.get(f"{API}/incidents/{inc['id']}", headers=headers(world.res_a2)).status_code == 404
    assert client.get(f"{API}/incidents/{inc['id']}", headers=headers(world.mgr_b)).status_code == 404
    url = f"{API}/incidents/{inc['id']}/transition"
    assert client.post(url, headers=headers(world.res_a1), json={"action": "acknowledge"}).status_code == 403
    assert client.post(url, headers=headers(world.guard), json={"action": "resolve"}).status_code == 422
    r = client.post(url, headers=headers(world.guard), json={"action": "resolve", "resolution": "False alarm"})
    assert r.status_code == 200 and r.json()["status"] == "resolved"


# ------------------------------------------------------------------ directory
def test_directory_is_opt_in(client, db, world):
    pid = str(world.pa.id)
    assert client.get(f"{API}/directory", headers=headers(world.res_a2), params={"project_id": pid}).json() == []
    r = client.put(f"{API}/directory/profile", headers=headers(world.res_a1), json={
        "project_id": pid, "show_name": True, "show_unit": False, "profession": "Architect", "show_profession": True})
    assert r.status_code == 200, r.text
    rows = client.get(f"{API}/directory", headers=headers(world.res_a2), params={"project_id": pid}).json()
    assert rows == [{"name": "Rita Resident", "unit_number": None, "profession": "Architect", "bio": None}]
    assert client.get(f"{API}/directory", headers=headers(world.res_x1),
                      params={"project_id": pid}).status_code == 404
