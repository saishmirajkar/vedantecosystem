"""Essential services: catalog visibility, orders with fee confirmation, slots, cut-offs, OTP/photo proof, billing on
delivery, subscriptions (idempotent generation, skip/vacation/pause/resume, edits, cancel), day sheet."""

import re
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.utils import local_today
from app.modules.billing.models import UnitAccount
from app.modules.essential_services import service
from app.modules.essential_services.models import ServiceOrder, ServiceSubscription
from app.modules.notifications.models import Notification
from app.modules.platform_core.service import project_timezone
from tests.factories import headers

API = "/api/v1/services"
D = Decimal


def balance(db, unit):
    return db.execute(select(UnitAccount.balance).where(UnitAccount.unit_id == unit.id)).scalar_one_or_none() or D(0)


def today(db, world):
    return local_today(project_timezone(db, world.pa))


def make_provider(client, world, cutoff="23:59", capacity=1):
    h = headers(world.mgr_a)
    templates = {str(d): [{"start": "10:00", "end": "12:00", "capacity": capacity}] for d in range(7)}
    r = client.post(f"{API}/providers", headers=h, json={"name": "Fresh & Clean Co", "cutoff_time": cutoff,
                                                         "slot_templates": templates})
    assert r.status_code == 201, r.text
    p = r.json()
    for cat in ("daily_essentials", "home_cleaning"):
        r = client.post(f"{API}/providers/{p['id']}/assignments", headers=h,
                        json={"project_id": str(world.pa.id), "category_code": cat})
        assert r.status_code == 201, r.text
    return p


@pytest.fixture()
def shop(client, world):
    h = headers(world.mgr_a)
    p = make_provider(client, world)
    milk = client.post(f"{API}/catalog", headers=h, json={
        "category_code": "daily_essentials", "provider_id": p["id"], "name": "Toned milk", "unit_of_measure": "litre",
        "price": "30", "lead_time_hours": 0}).json()
    cleaning = client.post(f"{API}/catalog", headers=h, json={
        "category_code": "home_cleaning", "provider_id": p["id"], "name": "Deep cleaning 2BHK", "price": "500",
        "tax_rate": "18", "is_visit": True, "lead_time_hours": 2, "subscribable": False}).json()
    return {"provider": p, "milk": milk, "cleaning": cleaning}


def order(client, user, unit, items, day, **kw):
    return client.post(f"{API}/orders", headers=headers(user), json={
        "unit_id": str(unit.id), "items": items, "scheduled_date": str(day), **kw})


def slot_id(client, world, shop, day):
    r = client.get(f"{API}/slots", headers=headers(world.res_a1), params={
        "project_id": str(world.pa.id), "provider_id": shop["provider"]["id"], "date": str(day)})
    assert r.status_code == 200, r.text
    return r.json()[0]["id"]


def latest_otp(db, user):
    n = db.execute(select(Notification).where(Notification.user_id == user.id, Notification.category == "service")
                   .order_by(Notification.created_at.desc())).scalars().first()
    return re.search(r"code (\d{4})", n.body).group(1)


# ------------------------------------------------------------------ catalog
def test_catalog_visibility(client, world, shop):
    rows = client.get(f"{API}/catalog", headers=headers(world.res_a1), params={"project_id": str(world.pa.id)}).json()
    assert {r["name"] for r in rows} == {"Toned milk", "Deep cleaning 2BHK"}
    assert client.get(f"{API}/catalog", headers=headers(world.res_x1),
                      params={"project_id": str(world.pa.id)}).status_code == 404
    assert client.get(f"{API}/catalog", headers=headers(world.res_x1),
                      params={"project_id": str(world.pb.id)}).json() == []
    # residents cannot manage the catalog; another project's manager cannot edit a provider serving project A
    assert client.post(f"{API}/catalog", headers=headers(world.res_a1), json={
        "category_code": "groceries", "provider_id": shop["provider"]["id"], "name": "Bread",
        "price": "40"}).status_code == 403
    assert client.patch(f"{API}/providers/{shop['provider']['id']}", headers=headers(world.mgr_b),
                        json={"name": "Hijacked"}).status_code == 403


# ------------------------------------------------------------------ orders
def test_order_fee_confirmation_delivery_otp_and_billing(client, db, world, shop):
    day = today(db, world) + timedelta(days=2)
    items = [{"catalog_item_id": shop["milk"]["id"], "quantity": "2"}]
    r = order(client, world.res_a1, world.ua1, items, day)
    assert r.status_code == 409 and r.json()["error"]["code"] == "fee_mismatch"
    r = order(client, world.res_a1, world.ua1, items, day, expected_total="60")
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["status"] == "placed" and D(o["total"]) == D("60") and o["change_deadline"]
    assert balance(db, world.ua1) == D(0)  # billed only on delivery
    # delivery day arrives
    db.get(ServiceOrder, o["id"]).scheduled_date = today(db, world)
    db.commit()
    tr = f"{API}/orders/{o['id']}/transition"
    assert client.post(tr, headers=headers(world.res_a1), json={"action": "dispatch"}).status_code == 403
    r = client.post(tr, headers=headers(world.desk), json={"action": "dispatch"})
    assert r.status_code == 200 and r.json()["status"] == "out_for_delivery"
    otp = latest_otp(db, world.res_a1)
    wrong = "0000" if otp != "0000" else "1111"
    r = client.post(f"{API}/orders/{o['id']}/proof", headers=headers(world.desk), json={"otp": wrong})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_otp"
    r = client.post(f"{API}/orders/{o['id']}/proof", headers=headers(world.desk), json={"otp": otp})
    assert r.status_code == 200 and r.json()["status"] == "delivered"
    assert balance(db, world.ua1) == D("60.00")
    # resident rates once; rating updates the provider
    r = client.post(f"{API}/orders/{o['id']}/confirm", headers=headers(world.res_a1), json={"rating": 4})
    assert r.status_code == 200 and r.json()["rating"] == 4
    assert client.post(f"{API}/orders/{o['id']}/confirm", headers=headers(world.res_a1),
                       json={"rating": 5}).status_code == 409
    prov = client.get(f"{API}/providers", headers=headers(world.mgr_a)).json()[0]
    assert D(prov["rating"]) == D("4.00")


def test_otp_attempts_are_limited(client, db, world, shop):
    day = today(db, world) + timedelta(days=2)
    o = order(client, world.res_a1, world.ua1, [{"catalog_item_id": shop["milk"]["id"], "quantity": "1"}], day,
              expected_total="30").json()
    db.get(ServiceOrder, o["id"]).scheduled_date = today(db, world)
    db.commit()
    client.post(f"{API}/orders/{o['id']}/transition", headers=headers(world.desk), json={"action": "dispatch"})
    otp = latest_otp(db, world.res_a1)
    wrong = "0000" if otp != "0000" else "1111"
    for _ in range(service.MAX_OTP_FAILURES):
        assert client.post(f"{API}/orders/{o['id']}/proof", headers=headers(world.desk),
                           json={"otp": wrong}).status_code == 422
    r = client.post(f"{API}/orders/{o['id']}/proof", headers=headers(world.desk), json={"otp": otp})
    assert r.status_code == 409  # locked: photo proof required now
    assert balance(db, world.ua1) == D(0)


def test_visit_slot_capacity_and_release(client, db, world, shop):
    day = today(db, world) + timedelta(days=2)
    items = [{"catalog_item_id": shop["cleaning"]["id"], "quantity": "1"}]
    assert order(client, world.res_a1, world.ua1, items, day, expected_total="590").status_code == 422  # slot needed
    sid = slot_id(client, world, shop, day)
    r = order(client, world.res_a1, world.ua1, items, day, slot_id=sid, expected_total="590")
    assert r.status_code == 201, r.text
    first = r.json()
    assert first["slot_label"] == "10:00-12:00"
    assert order(client, world.res_a2, world.ua2, items, day, slot_id=sid, expected_total="590").status_code == 409
    r = client.post(f"{API}/orders/{first['id']}/transition", headers=headers(world.res_a1),
                    json={"action": "cancel"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert order(client, world.res_a2, world.ua2, items, day, slot_id=sid, expected_total="590").status_code == 201


def test_cutoff_blocks_late_orders(client, db, world):
    p = make_provider(client, world, cutoff="00:00")
    milk = client.post(f"{API}/catalog", headers=headers(world.mgr_a), json={
        "category_code": "daily_essentials", "provider_id": p["id"], "name": "Curd", "price": "20",
        "lead_time_hours": 0}).json()
    items = [{"catalog_item_id": milk["id"], "quantity": "1"}]
    r = order(client, world.res_a1, world.ua1, items, today(db, world) + timedelta(days=1), expected_total="20")
    assert r.status_code == 422 and "Too late" in r.json()["error"]["message"]
    assert order(client, world.res_a1, world.ua1, items, today(db, world) + timedelta(days=2),
                 expected_total="20").status_code == 201


def test_order_visibility_and_staff_actions(client, db, world, shop):
    day = today(db, world) + timedelta(days=2)
    o = order(client, world.res_a1, world.ua1, [{"catalog_item_id": shop["milk"]["id"], "quantity": "1"}], day,
              expected_total="30").json()
    assert client.get(f"{API}/orders/{o['id']}", headers=headers(world.res_a2)).status_code == 404
    assert client.get(f"{API}/orders/{o['id']}", headers=headers(world.mgr_b)).status_code == 404
    assert client.get(f"{API}/orders/{o['id']}", headers=headers(world.desk)).status_code == 200
    assert client.get(f"{API}/orders", headers=headers(world.res_a2)).json()["total"] == 0
    tr = f"{API}/orders/{o['id']}/transition"
    assert client.post(tr, headers=headers(world.desk), json={"action": "fail"}).status_code == 422
    r = client.post(tr, headers=headers(world.desk), json={"action": "fail", "reason": "Out of stock"})
    assert r.status_code == 200 and r.json()["status"] == "failed"
    assert client.post(tr, headers=headers(world.res_a1), json={"action": "cancel"}).status_code == 409


def test_day_sheet(client, db, world, shop):
    day = today(db, world) + timedelta(days=2)
    order(client, world.res_a1, world.ua1, [{"catalog_item_id": shop["milk"]["id"], "quantity": "2"}], day,
          expected_total="60")
    order(client, world.res_b1, world.ub1, [{"catalog_item_id": shop["milk"]["id"], "quantity": "1.5"}], day,
          expected_total="45")
    params = {"project_id": str(world.pa.id), "date": str(day)}
    sheet = client.get(f"{API}/day-sheet", headers=headers(world.desk), params=params).json()
    assert len(sheet["orders"]) == 2
    assert sheet["item_totals"] == {"Toned milk (litre)": "3.5"}
    assert client.get(f"{API}/day-sheet", headers=headers(world.res_a1), params=params).status_code in (403, 404)
    assert client.get(f"{API}/day-sheet", headers=headers(world.mgr_b), params=params).status_code == 404


# ------------------------------------------------------------------ subscriptions
def _orders(db, sub_id, status="placed"):
    return list(db.execute(select(ServiceOrder).where(ServiceOrder.subscription_id == sub_id,
                                                      ServiceOrder.status == status)
                           .order_by(ServiceOrder.occurrence_date)).scalars())


def _subscribe(client, db, world, shop, **kw):
    start = today(db, world) + timedelta(days=1)
    body = {"unit_id": str(world.ua1.id), "catalog_item_id": shop["milk"]["id"], "quantity": "2",
            "frequency": "daily", "start_date": str(start), "expected_unit_total": "60", **kw}
    r = client.post(f"{API}/subscriptions", headers=headers(world.res_a1), json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_subscription_generation_is_idempotent(client, db, world, shop):
    r = client.post(f"{API}/subscriptions", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "catalog_item_id": shop["milk"]["id"], "quantity": "2",
        "start_date": str(today(db, world) + timedelta(days=1))})
    assert r.status_code == 409  # per-delivery price must be confirmed
    sub = _subscribe(client, db, world, shop)
    assert D(sub["unit_price"]) == D("30") and D(sub["per_delivery_total"]) == D("60")
    horizon = 7  # default subscription_horizon_days
    assert len(_orders(db, sub["id"])) == horizon  # tomorrow .. today+7
    assert service.generate_all(db)["orders_created"] == 0
    r = client.post(f"{API}/subscriptions/generate", headers=headers(world.mgr_a),
                    params={"project_id": str(world.pa.id)})
    assert r.status_code == 200 and r.json()["orders_created"] == 0
    assert db.execute(select(func.count()).select_from(ServiceOrder)).scalar_one() == horizon
    # price change in the catalog does not affect the confirmed subscription
    client.patch(f"{API}/catalog/{shop['milk']['id']}", headers=headers(world.mgr_a), json={"price": "35"})
    db.get(ServiceSubscription, sub["id"]).generated_through = today(db, world)  # force regeneration window
    db.commit()
    service.generate_all(db)
    assert all(o.total == D("60.00") for o in _orders(db, sub["id"]))


def test_subscription_start_respects_cutoff(client, db, world, shop):
    r = client.post(f"{API}/subscriptions", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "catalog_item_id": shop["milk"]["id"], "quantity": "1",
        "start_date": str(today(db, world)), "expected_unit_total": "30"})
    assert r.status_code == 422 and "earliest" in r.json()["error"]["details"]


def test_skip_vacation_pause_resume(client, db, world, shop):
    sub = _subscribe(client, db, world, shop)
    t = today(db, world)
    url = f"{API}/subscriptions/{sub['id']}"
    assert client.post(f"{url}/skip", headers=headers(world.res_a1), json={"date": str(t)}).status_code == 422
    r = client.post(f"{url}/skip", headers=headers(world.res_a1), json={"date": str(t + timedelta(days=2))})
    assert r.status_code == 200, r.text
    assert len(_orders(db, sub["id"])) == 6
    r = client.post(f"{url}/vacation", headers=headers(world.res_a1), json={
        "start_date": str(t + timedelta(days=4)), "end_date": str(t + timedelta(days=5))})
    assert r.status_code == 200
    assert len(_orders(db, sub["id"])) == 4
    # neighbour cannot touch it; staff can see but not change it
    assert client.post(f"{url}/pause", headers=headers(world.res_a2),
                       json={"start_date": str(t + timedelta(days=1))}).status_code == 404
    assert client.post(f"{url}/pause", headers=headers(world.mgr_a),
                       json={"start_date": str(t + timedelta(days=1))}).status_code == 403
    r = client.post(f"{url}/pause", headers=headers(world.res_a1), json={"start_date": str(t + timedelta(days=1))})
    assert r.status_code == 200 and r.json()["status"] == "paused" and r.json()["next_deliveries"] == []
    assert len(_orders(db, sub["id"])) == 0
    r = client.post(f"{url}/resume", headers=headers(world.res_a1))
    assert r.status_code == 200 and r.json()["status"] == "active"
    placed = _orders(db, sub["id"])
    # the skip and the vacation still hold after resuming the open-ended pause
    assert [o.occurrence_date for o in placed] == [t + timedelta(days=k) for k in (1, 3, 6, 7)]
    # no duplicate orders for any date
    dates = db.execute(select(ServiceOrder.occurrence_date).where(ServiceOrder.subscription_id == sub["id"])).all()
    assert len(dates) == len(set(dates))


def test_subscription_edit_and_cancel(client, db, world, shop):
    sub = _subscribe(client, db, world, shop)
    url = f"{API}/subscriptions/{sub['id']}"
    assert client.patch(url, headers=headers(world.res_a1), json={"quantity": "3"}).status_code == 409
    r = client.patch(url, headers=headers(world.res_a1), json={"quantity": "3", "expected_unit_total": "90"})
    assert r.status_code == 200, r.text
    assert {o.total for o in _orders(db, sub["id"])} == {D("90.00")}
    r = client.patch(url, headers=headers(world.res_a1), json={"days_of_week": [0]})
    assert r.status_code == 200
    assert all(o.occurrence_date.weekday() == 0 for o in _orders(db, sub["id"]))
    r = client.post(f"{url}/cancel", headers=headers(world.res_a1))
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert _orders(db, sub["id"]) == []
    assert service.generate_all(db)["orders_created"] == 0
