"""Billing: rules, idempotent cycle generation, ledger, mock gateway webhooks, offline payments, FIFO allocation,
waivers via approval, late fees, ad-hoc charges, opening balances, scope isolation."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.integrations.payments import SIGNATURE_HEADER, MockGateway
from app.modules.billing import service as billing
from app.modules.billing.models import Invoice, LedgerEntry, PendingCharge, UnitAccount
from tests.factories import headers

API = "/api/v1/billing"
D = Decimal


@pytest.fixture()
def billed(client, db, world):
    """Charge rules for project A and a generated cycle for last month (so invoices are already due)."""
    h = headers(world.mgr_a)
    r = client.post(f"{API}/charge-rules", headers=h, json={
        "project_id": str(world.pa.id), "charge_type_code": "maintenance", "name": "Maintenance",
        "basis": "per_sqft_carpet", "rate": "3", "tax_rate": "18", "effective_from": "2025-01-01"})
    assert r.status_code == 201, r.text
    r = client.post(f"{API}/charge-rules", headers=h, json={
        "project_id": str(world.pa.id), "charge_type_code": "sinking_fund", "name": "Sinking fund",
        "basis": "flat", "rate": "500", "effective_from": "2025-01-01"})
    assert r.status_code == 201, r.text
    today = date.today()
    start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    end = today.replace(day=1) - timedelta(days=1)
    r = client.post(f"{API}/cycles", headers=h, json={"project_id": str(world.pa.id), "period_start": str(start),
                                                      "period_end": str(end), "due_date": str(start + timedelta(days=10))})
    assert r.status_code == 201, r.text
    cycle = r.json()
    r = client.post(f"{API}/cycles/{cycle['id']}/generate", headers=h)
    assert r.status_code == 200, r.text
    return {"cycle": cycle, "generation": r.json()}


def balance(db, unit):
    return db.execute(select(UnitAccount.balance).where(UnitAccount.unit_id == unit.id)).scalar_one()


def test_cycle_generation_amounts_and_idempotency(client, db, world, billed):
    assert billed["generation"]["invoices_created"] == 3  # A-101, A-102, B-101 (project A only)
    # 1000 sqft * 3 = 3000 + 18% = 3540, + 500 sinking fund = 4040
    assert balance(db, world.ua1) == D("4040.00")
    assert balance(db, world.ua2) == D("4748.00")
    assert balance(db, world.ub1) == D("3686.00")
    # Re-running generation creates nothing new.
    r = client.post(f"{API}/cycles/{billed['cycle']['id']}/generate", headers=headers(world.mgr_a))
    assert r.json()["invoices_created"] == 0
    assert db.execute(select(func.count()).select_from(Invoice)).scalar_one() == 3
    assert balance(db, world.ua1) == D("4040.00")
    # Ledger matches account balance.
    entries = db.execute(select(LedgerEntry).where(LedgerEntry.unit_id == world.ua1.id)).scalars().all()
    assert sum(e.debit - e.credit for e in entries) == D("4040.00")


def test_overlapping_cycle_and_rule_rejected(client, world, billed):
    c = billed["cycle"]
    r = client.post(f"{API}/cycles", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "period_start": c["period_start"], "period_end": c["period_end"]})
    assert r.status_code == 409
    r = client.post(f"{API}/charge-rules", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "charge_type_code": "maintenance", "name": "Dup", "basis": "flat",
        "rate": "100", "effective_from": "2026-01-01"})
    assert r.status_code == 409


def test_billing_scope_isolation(client, world, billed):
    # Resident sees only own invoices and dues.
    inv = client.get(f"{API}/invoices", headers=headers(world.res_a1)).json()
    assert {i["unit_number"] for i in inv["items"]} == {"A-101"}
    other = client.get(f"{API}/invoices?unit_id={world.ua2.id}", headers=headers(world.res_a1)).json()
    assert other["items"] == []
    a2_invoice = client.get(f"{API}/invoices", headers=headers(world.res_a2)).json()["items"][0]
    assert client.get(f"{API}/invoices/{a2_invoice['id']}", headers=headers(world.res_a1)).status_code == 404
    assert client.get(f"{API}/ledger?unit_id={world.ua2.id}", headers=headers(world.res_a1)).status_code == 404
    assert client.get(f"{API}/dues?unit_id={world.ua2.id}", headers=headers(world.res_a1)).status_code == 404
    # Manager of project B sees nothing of project A.
    assert client.get(f"{API}/invoices", headers=headers(world.mgr_b)).json()["total"] == 0
    assert client.get(f"{API}/invoices/{a2_invoice['id']}", headers=headers(world.mgr_b)).status_code == 404
    # Residents cannot create cycles or rules.
    r = client.post(f"{API}/cycles", headers=headers(world.res_a1), json={
        "project_id": str(world.pa.id), "period_start": "2030-01-01", "period_end": "2030-01-31"})
    assert r.status_code == 403
    assert client.get(f"{API}/charge-rules", headers=headers(world.res_a1)).status_code == 403


def test_my_dues(client, world, billed):
    dues = client.get(f"{API}/dues", headers=headers(world.res_a1)).json()
    assert len(dues) == 1
    d = dues[0]
    assert D(d["outstanding"]) == D("4040.00")
    assert D(d["overdue"]) == D("4040.00")  # last month's cycle, due date passed
    assert d["can_pay"] is True


def _pay_online(client, user, unit, amount=None, outcome="success"):
    body = {"unit_id": str(unit.id)}
    if amount is not None:
        body["amount"] = str(amount)
    r = client.post(f"{API}/payments/link", headers=headers(user), json=body)
    assert r.status_code == 201, r.text
    link = r.json()
    r = client.post(f"{API}/mock-checkout/{link['order_id']}/complete", headers=headers(user),
                    json={"outcome": outcome})
    assert r.status_code == 200, r.text
    return link, r.json()


def test_online_payment_full_flow(client, db, world, billed):
    link, pay = _pay_online(client, world.res_a1, world.ua1)
    assert D(link["amount"]) == D("4040.00")
    assert pay["status"] == "succeeded"
    assert pay["receipt_id"]
    assert len(pay["allocations"]) == 1
    assert balance(db, world.ua1) == D("0.00")
    inv = client.get(f"{API}/invoices", headers=headers(world.res_a1)).json()["items"][0]
    assert inv["status"] == "paid"
    receipt = client.get(f"{API}/receipts/{pay['receipt_id']}", headers=headers(world.res_a1))
    assert receipt.status_code == 200
    assert client.get(f"{API}/receipts/{pay['receipt_id']}", headers=headers(world.res_a2)).status_code == 404
    # Nothing due any more.
    r = client.post(f"{API}/payments/link", headers=headers(world.res_a1), json={"unit_id": str(world.ua1.id)})
    assert r.status_code == 422


def test_failed_payment_changes_nothing(client, db, world, billed):
    _, pay = _pay_online(client, world.res_a1, world.ua1, outcome="failure")
    assert pay["status"] == "failed"
    assert balance(db, world.ua1) == D("4040.00")


def test_partial_payments_and_overpayment_guard(client, db, world, billed):
    _, pay = _pay_online(client, world.res_a1, world.ua1, amount="1000")
    assert balance(db, world.ua1) == D("3040.00")
    inv = client.get(f"{API}/invoices", headers=headers(world.res_a1)).json()["items"][0]
    assert inv["status"] == "partially_paid"
    assert D(inv["outstanding"]) == D("3040.00")
    r = client.post(f"{API}/payments/link", headers=headers(world.res_a1),
                    json={"unit_id": str(world.ua1.id), "amount": "5000"})
    assert r.status_code == 422


def test_resident_cannot_pay_for_other_unit(client, world, billed):
    r = client.post(f"{API}/payments/link", headers=headers(world.res_a1), json={"unit_id": str(world.ua2.id)})
    assert r.status_code == 404
    # Nor complete someone else's checkout.
    link = client.post(f"{API}/payments/link", headers=headers(world.res_a2),
                       json={"unit_id": str(world.ua2.id)}).json()
    r = client.post(f"{API}/mock-checkout/{link['order_id']}/complete", headers=headers(world.res_a1), json={})
    assert r.status_code == 404


def test_webhook_signature_and_replay(client, db, world, billed):
    link = client.post(f"{API}/payments/link", headers=headers(world.res_a1),
                       json={"unit_id": str(world.ua1.id)}).json()
    gw = MockGateway()
    body = gw.build_event(order_id=link["order_id"], amount=D(link["amount"]), success=True)
    # Bad signature: rejected, nothing settled.
    r = client.post(f"{API}/webhooks/mock", content=body, headers={SIGNATURE_HEADER: "deadbeef"})
    assert r.status_code == 400
    r = client.post(f"{API}/webhooks/mock", content=body)
    assert r.status_code == 400
    assert balance(db, world.ua1) == D("4040.00")
    # Valid signature: settled once; replays are acknowledged but not re-applied.
    sig = {SIGNATURE_HEADER: gw.sign(body)}
    r = client.post(f"{API}/webhooks/mock", content=body, headers=sig)
    assert r.status_code == 200 and r.json()["outcome"] == "settled", r.text
    for _ in range(3):
        r = client.post(f"{API}/webhooks/mock", content=body, headers=sig)
        assert r.json()["status"] == "duplicate"
    assert balance(db, world.ua1) == D("0.00")
    # A different event for the same order does not double-credit.
    body2 = gw.build_event(order_id=link["order_id"], amount=D(link["amount"]), success=True)
    r = client.post(f"{API}/webhooks/mock", content=body2, headers={SIGNATURE_HEADER: gw.sign(body2)})
    assert r.json()["outcome"] == "already_settled"
    assert balance(db, world.ua1) == D("0.00")


def test_webhook_amount_mismatch_flags_review(client, db, world, billed):
    link = client.post(f"{API}/payments/link", headers=headers(world.res_a1),
                       json={"unit_id": str(world.ua1.id)}).json()
    gw = MockGateway()
    body = gw.build_event(order_id=link["order_id"], amount=D("1.00"), success=True)
    r = client.post(f"{API}/webhooks/mock", content=body, headers={SIGNATURE_HEADER: gw.sign(body)})
    assert r.json()["outcome"] == "amount_mismatch"
    assert balance(db, world.ua1) == D("4040.00")
    p = client.get(f"{API}/payments/{link['payment_id']}", headers=headers(world.mgr_a)).json()
    assert p["status"] == "review"


def test_offline_payment_idempotency_and_reversal(client, db, world, billed):
    h = {**headers(world.mgr_a), "Idempotency-Key": "cheque-778899"}
    body = {"unit_id": str(world.ua2.id), "amount": "4748", "method": "cheque", "reference": "778899"}
    r1 = client.post(f"{API}/payments/offline", headers=h, json=body)
    assert r1.status_code == 201, r1.text
    r2 = client.post(f"{API}/payments/offline", headers=h, json=body)
    assert r2.status_code == 201
    assert r2.headers.get("Idempotent-Replayed") == "true"
    assert r2.json()["id"] == r1.json()["id"]
    assert balance(db, world.ua2) == D("0.00")
    # Same key, different body: conflict.
    r3 = client.post(f"{API}/payments/offline", headers=h, json={**body, "amount": "100"})
    assert r3.status_code == 409
    # Same cheque reference without a key: duplicate detection.
    r4 = client.post(f"{API}/payments/offline", headers=headers(world.mgr_a), json=body)
    assert r4.status_code == 409
    # Residents cannot record offline payments.
    assert client.post(f"{API}/payments/offline", headers=headers(world.res_a2),
                       json={**body, "reference": "1"}).status_code == 403
    # Bounced cheque.
    r = client.post(f"{API}/payments/{r1.json()['id']}/reverse", headers=headers(world.mgr_a),
                    json={"reason": "Cheque bounced"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "reversed"
    assert balance(db, world.ua2) == D("4748.00")
    inv = client.get(f"{API}/invoices", headers=headers(world.res_a2)).json()["items"][0]
    assert inv["status"] == "issued"


def test_fifo_allocation_and_advance_credit(client, db, world, billed):
    # A second (ad-hoc) invoice for the unit.
    import uuid

    billing.post_charge(db, unit_id=world.ua1.id, charge_code="misc", description="Key card", amount=D("200"),
                        source_type="test", source_id=uuid.uuid4())
    db.commit()
    assert balance(db, world.ua1) == D("4240.00")
    r = client.post(f"{API}/payments/offline", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ua1.id), "amount": "4100", "method": "cash"})
    assert r.status_code == 201, r.text
    allocs = r.json()["allocations"]
    # Oldest (cycle) invoice settled first, then 60 towards the ad-hoc invoice.
    assert [D(a["amount"]) for a in allocs] == [D("4040.00"), D("60.00")]


def test_waiver_requires_second_person_approval(client, db, world, billed):
    inv = client.get(f"{API}/invoices", headers=headers(world.res_a1)).json()["items"][0]
    r = client.post(f"{API}/waivers", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ua1.id), "invoice_id": inv["id"], "amount": "500", "reason": "Water outage credit"})
    assert r.status_code == 201, r.text
    w = r.json()
    assert w["status"] == "pending_approval"
    assert balance(db, world.ua1) == D("4040.00")  # nothing changes until approved
    # Requester cannot approve their own waiver.
    r = client.post(f"{API}/../approvals/{w['approval_id']}/approve".replace("/billing/..", ""),
                    headers=headers(world.mgr_a), json={})
    assert r.status_code == 403
    # Residents cannot request waivers.
    assert client.post(f"{API}/waivers", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "invoice_id": inv["id"], "amount": "1", "reason": "please waive"}
    ).status_code == 403
    # Exceeding the outstanding amount is rejected.
    assert client.post(f"{API}/waivers", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ua1.id), "invoice_id": inv["id"], "amount": "99999", "reason": "too much"}
    ).status_code == 422
    # The developer owner (approve_waiver, company-wide) approves.
    r = client.post(f"/api/v1/approvals/{w['approval_id']}/approve", headers=headers(world.owner), json={})
    assert r.status_code == 200, r.text
    assert balance(db, world.ua1) == D("3540.00")
    inv2 = client.get(f"{API}/invoices/{inv['id']}", headers=headers(world.res_a1)).json()
    assert D(inv2["amount_waived"]) == D("500.00")
    assert D(inv2["outstanding"]) == D("3540.00")


def test_debit_adjustment_creates_invoice_on_approval(client, db, world, billed):
    r = client.post(f"{API}/waivers", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ua1.id), "kind": "debit_adjustment", "amount": "250",
        "reason": "Replacement access card"})
    assert r.status_code == 201, r.text
    a = r.json()["approval_id"]
    r = client.post(f"/api/v1/approvals/{a}/reject", headers=headers(world.owner), json={"note": "No"})
    assert r.status_code == 200, r.text
    assert balance(db, world.ua1) == D("4040.00")
    r = client.post(f"{API}/waivers", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ua1.id), "kind": "debit_adjustment", "amount": "250",
        "reason": "Replacement access card"})
    client.post(f"/api/v1/approvals/{r.json()['approval_id']}/approve", headers=headers(world.owner), json={})
    assert balance(db, world.ua1) == D("4290.00")


def test_late_fees(client, db, world, billed):
    h = headers(world.admin)
    client.patch(f"/api/v1/projects/{world.pa.id}/settings", headers=h,
                 json={"billing": {"late_fee": {"enabled": True, "fee_type": "percent", "value": "2", "grace_days": 0}}})
    r = client.post(f"{API}/late-fees/apply", headers=headers(world.mgr_a), json={"project_id": str(world.pa.id)})
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 3
    assert balance(db, world.ua1) == D("4120.80")  # 2% of 4040
    # Second run applies nothing.
    r = client.post(f"{API}/late-fees/apply", headers=headers(world.mgr_a), json={"project_id": str(world.pa.id)})
    assert r.json()["applied"] == 0
    assert balance(db, world.ua1) == D("4120.80")


def test_adhoc_charges_per_order_and_consolidated(client, db, world, billed):
    import uuid

    src = uuid.uuid4()
    res = billing.post_charge(db, unit_id=world.ua2.id, charge_code="amenity_booking", description="Clubhouse",
                              amount=D("1000"), source_type="amenity_booking", source_id=src)
    assert res["mode"] == "per_order" and res["total"] == D("1180.00")
    again = billing.post_charge(db, unit_id=world.ua2.id, charge_code="amenity_booking", description="Clubhouse",
                                amount=D("1000"), source_type="amenity_booking", source_id=src)
    assert again.get("replayed") and again["invoice_id"] == res["invoice_id"]
    assert balance(db, world.ua2) == D("5928.00")
    # Reverse after payment: credit is released and the cycle invoice benefits.
    billing.reverse_charge(db, source_type="amenity_booking", source_id=src, reason="cancelled")
    assert balance(db, world.ua2) == D("4748.00")
    assert billing.reverse_charge(db, source_type="amenity_booking", source_id=src, reason="x").get("replayed")
    # Consolidated mode: pending until the next cycle.
    client.patch(f"/api/v1/projects/{world.pa.id}/settings", headers=headers(world.admin),
                 json={"billing": {"adhoc_billing_mode": "consolidated"}})
    db.expire_all()
    src2 = uuid.uuid4()
    res = billing.post_charge(db, unit_id=world.ua2.id, charge_code="service_order", description="Milk",
                              amount=D("60"), source_type="service_order", source_id=src2)
    assert res["mode"] == "consolidated"
    assert balance(db, world.ua2) == D("4748.00")
    today = date.today()
    start = today.replace(day=1)
    r = client.post(f"{API}/cycles", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "period_start": str(start),
        "period_end": str((start + timedelta(days=32)).replace(day=1) - timedelta(days=1))})
    client.post(f"{API}/cycles/{r.json()['id']}/generate", headers=headers(world.mgr_a))
    pc = db.execute(select(PendingCharge).where(PendingCharge.source_id == src2)).scalar_one()
    assert pc.invoice_line_id is not None
    assert balance(db, world.ua2) == D("4748.00") * 2 + D("60.00")


def test_overpaid_reversal_releases_credit_to_next_invoice(client, db, world, billed):
    import uuid

    src = uuid.uuid4()
    billing.post_charge(db, unit_id=world.ub1.id, charge_code="misc", description="Fob", amount=D("100"),
                        source_type="test", source_id=src)
    db.commit()
    client.post(f"{API}/payments/offline", headers=headers(world.mgr_a), json={
        "unit_id": str(world.ub1.id), "amount": "3786", "method": "cash"})
    assert balance(db, world.ub1) == D("0.00")
    billing.reverse_charge(db, source_type="test", source_id=src, reason="refund")
    assert balance(db, world.ub1) == D("-100.00")  # advance credit
    billing.post_charge(db, unit_id=world.ub1.id, charge_code="misc", description="Fob 2", amount=D("150"),
                        source_type="test", source_id=uuid.uuid4())
    assert balance(db, world.ub1) == D("50.00")
    dues = billing.unit_dues(db, world.admin_ctx, world.ub1.id)
    assert dues["outstanding"] == D("50.00")


def test_opening_balances_dry_run_and_import(client, db, world):
    h = headers(world.mgr_a)
    body = {"project_id": str(world.pa.id), "as_of": "2026-03-31", "rows": [
        {"unit_number": "A-101", "amount": "1500"}, {"unit_number": "A-102", "amount": "-300"},
        {"unit_number": "Z-999", "amount": "10"}]}
    r = client.post(f"{API}/opening-balances", headers=h, json=body)
    assert r.status_code == 200
    assert r.json()["errors"] == 1
    r = client.post(f"{API}/opening-balances", headers=h, json={**body, "dry_run": False})
    assert r.status_code == 422
    body["rows"] = body["rows"][:2]
    r = client.post(f"{API}/opening-balances", headers=h, json={**body, "dry_run": False})
    assert r.status_code == 200, r.text
    assert balance(db, world.ua1) == D("1500.00")
    assert balance(db, world.ua2) == D("-300.00")
    r = client.post(f"{API}/opening-balances", headers=h, json=body)
    assert {row["status"] for row in r.json()["rows"]} == {"already_imported"}


def test_ledger_is_append_only(db, world, billed):
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("UPDATE ledger_entries SET debit = 0"))
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("DELETE FROM ledger_entries"))


def test_collections_summary(client, world, billed):
    _pay_online(client, world.res_a1, world.ua1)
    today = date.today()
    r = client.get(f"{API}/collections?start={today - timedelta(days=62)}&end={today}&project_id={world.pa.id}",
                   headers=headers(world.owner))
    assert r.status_code == 200, r.text
    body = r.json()
    assert D(body["billed"]) == D("12474.00")
    assert D(body["collected"]) == D("4040.00")
    assert D(body["outstanding"]) == D("8434.00")
    assert body["units_overdue"] == 2
    assert client.get(f"{API}/collections?start={today}&end={today}", headers=headers(world.res_a1)).status_code == 403
