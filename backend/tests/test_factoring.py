"""Property factoring (Scottish edition): title deeds, statement limits, and the agents' decisions end to end."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.utils import utcnow
from app.modules.billing.models import Invoice, InvoiceLine
from app.modules.billing.service import charge_type, create_invoice
from app.modules.factoring import service as fs
from app.modules.factoring.models import (
    AiDecision,
    ArrearsAction,
    ContractorInvoice,
    ContractorReview,
    CostGroup,
    InsuranceClaim,
    MaintenanceFund,
    QuoteRequest,
)
from app.modules.notifications.models import Notification
from app.modules.platform_core.models import StaffProfile, Vendor
from app.modules.property.models import ServiceRequest, ServiceRequestComment, WorkOrder
from app.orchestrator.llm import ScriptedProvider, set_provider_override
from tests.factories import grant, headers, make_user

API = "/api/v1"
FUTURE = date.today() + timedelta(days=365)


def _vendor(db, world, name, services, approved=True, expiry=FUTURE, login=None):
    v = Vendor(name=name, services=services, is_approved=approved, insurance_expiry=expiry, is_active=True)
    db.add(v)
    db.flush()
    user = None
    if login:
        user = make_user(db, f"{name} Office", login)
        grant(db, user, "contractor", "project", world.pa.id)
        db.add(StaffProfile(user_id=user.id, project_id=world.pa.id, staff_type="contractor", vendor_id=v.id))
        db.flush()
    return v, user


def _statement(client, world, **kw):
    body = {"project_id": str(world.pa.id), "effective_from": date.today().isoformat(),
            "services_text": "Common repairs, cleaning, gardening, buildings insurance.", "management_fee": "45.00",
            "delegated_authority_limit": "500", "emergency_spend_limit": "1000", "quotes_required_above": "1000",
            "quotes_required": 2, "consultation_required_above": "5000", **kw}
    return client.post(f"{API}/service-statements", headers=headers(world.mgr_a), json=body)


@pytest.fixture()
def factor(client, db, world):
    w = world
    f = type("F", (), {})()
    f.roof1, f.roof1_user = _vendor(db, w, "Roofwise Ltd", ["roofing", "gutters"], login="roofwise@example.com")
    f.roof2, f.roof2_user = _vendor(db, w, "Clyde Roofing", ["roofing"], login="clyde@example.com")
    f.sparks, f.sparks_user = _vendor(db, w, "Sparks Electrical", ["common_lighting", "electrical"],
                                      login="sparks@example.com")
    f.cowboy, _ = _vendor(db, w, "Cowboy Builders", ["roofing"], approved=False)
    h = headers(w.mgr_a)
    r = client.post(f"{API}/cost-groups", headers=h, json={
        "project_id": str(w.pa.id), "code": "development", "name": "Whole development",
        "deed_reference": "Deed of Conditions, clause 4", "shares": [
            {"unit_id": str(w.ua1.id), "share": "0.4"}, {"unit_id": str(w.ua2.id), "share": "0.35"},
            {"unit_id": str(w.ub1.id), "share": "0.25"}]})
    assert r.status_code == 201, r.text
    f.dev = r.json()["id"]
    for item, kws, who, ref in [
            ("Roof and chimneys", ["roof", "slate", "chimney"], "communal", "Deed of Conditions, clause 5(a)"),
            ("Gutters and downpipes", ["gutter", "downpipe", "rhone"], "communal", "Deed of Conditions, clause 5(b)"),
            ("Common stair lighting", ["stair light", "landing light", "close light"], "communal",
             "Deed of Conditions, clause 5(d)"),
            ("Windows of each flat", ["window", "glazing"], "homeowner", "Deed of Conditions, clause 7(a)"),
    ]:
        assert client.post(f"{API}/deed-responsibilities", headers=h, json={
            "project_id": str(w.pa.id), "item": item, "keywords": kws, "responsibility": who,
            "cost_group_id": f.dev, "deed_reference": ref}).status_code == 201
    assert _statement(client, w).status_code == 201
    fund = client.post(f"{API}/funds", headers=h, json={"project_id": str(w.pa.id), "name": "Development float",
                                                        "kind": "float", "cost_group_id": f.dev}).json()
    client.post(f"{API}/funds/{fund['id']}/movements", headers=h, json={
        "kind": "contribution", "direction": "in", "amount": "10000", "description": "Owners' float"})
    f.fund = fund["id"]
    assert client.post(f"{API}/insurance/policies", headers=h, json={
        "project_id": str(w.pa.id), "insurer": "Caledonian Mutual", "policy_number": "CM-1001",
        "sum_insured": "4500000", "premium": "3600", "excess": "250", "start_date": (date.today() - timedelta(
            days=100)).isoformat(), "end_date": (date.today() + timedelta(days=265)).isoformat()}).status_code == 201
    return f


def _report(client, user, unit, title, description):
    r = client.post(f"{API}/service-requests", headers=headers(user), json={
        "unit_id": str(unit.id), "title": title, "description": description})
    assert r.status_code == 201, r.text
    return r.json()


def _decisions(db, subject_id, kind=None):
    stmt = select(AiDecision).where(AiDecision.subject_id == subject_id)
    if kind:
        stmt = stmt.where(AiDecision.decision_type == kind)
    return db.execute(stmt.order_by(AiDecision.created_at)).scalars().all()


# ----------------------------------------------------------------------------------------- deeds and statement


def test_statement_rules_and_homeowners_are_told(client, db, world, factor):
    assert _statement(client, world, quotes_required_above="6000").status_code == 422
    bad_steps = [{"step": "legal_referral", "days_overdue": 30, "label": "Legal", "needs_person": False}]
    assert _statement(client, world, debt_steps=bad_steps).status_code == 422
    r = _statement(client, world, delegated_authority_limit="750")
    assert r.status_code == 201 and r.json()["version"] == 2
    told = db.execute(select(func.count()).select_from(Notification).where(
        Notification.user_id == world.res_a1.id, Notification.title.like("Written Statement%"))).scalar()
    assert told == 2
    dev = client.get(f"{API}/projects/{world.pa.id}/development", headers=headers(world.res_a1)).json()
    assert dev["statement"]["version"] == 2 and dev["statement"]["delegated_authority_limit"] == "750.00"
    assert dev["cost_groups"][0]["my_share"] == "0.400000" and "shares" not in dev["cost_groups"][0]
    assert client.get(f"{API}/projects/{world.pa.id}/development",
                      headers=headers(world.res_x1)).status_code == 404
    # shares must add up to one
    r = client.put(f"{API}/cost-groups/{factor.dev}/shares", headers=headers(world.mgr_a), json={"shares": [
        {"unit_id": str(world.ua1.id), "share": "0.5"}, {"unit_id": str(world.ua2.id), "share": "0.4"}]})
    assert r.status_code == 422


def test_apportionment_adds_up_to_the_penny(db, world, factor):
    g = db.get(CostGroup, factor.dev)
    parts = fs.apportion(db, g.id, Decimal("100.01"))
    assert sum(a for _, a in parts) == Decimal("100.01")
    assert dict(parts)[world.ua1.id] == Decimal("40.01")


# ---------------------------------------------------------------------------------------- maintenance decisions


def test_owners_own_repair_is_explained_with_the_deed(client, db, world, factor):
    sr = _report(client, world.res_a1, world.ua1, "Cracked window", "The window in my bedroom has a crack.")
    d = _decisions(db, sr["id"], "repair.triage")[0]
    assert d.status == "applied" and d.source == "rules" and d.outcome["responsibility"] == "homeowner"
    row = db.get(ServiceRequest, sr["id"])
    assert row.status == "cancelled" and "clause 7(a)" in row.cancel_reason
    reply = db.execute(select(ServiceRequestComment.body).where(
        ServiceRequestComment.service_request_id == row.id)).scalar()
    assert "clause 7(a)" in reply and "complaint" in reply
    assert not db.execute(select(WorkOrder.id).where(WorkOrder.service_request_id == row.id)).first()


def test_small_common_repair_is_instructed_within_the_limit(client, db, world, factor):
    sr = _report(client, world.res_b1, world.ub1, "Stair light out", "The landing light on the top floor is out.")
    triage = _decisions(db, sr["id"], "repair.triage")[0]
    route = _decisions(db, sr["id"], "repair.route")[0]
    assert triage.outcome["responsibility"] == "communal" and triage.outcome["trade"] == "common_lighting"
    assert route.status == "applied" and route.outcome["action"] == "instruct"
    assert route.outcome["vendor"] == "Sparks Electrical"
    assert any(f["code"] == "within_limit" for f in route.compliance["findings"])
    wo = db.execute(select(WorkOrder).where(WorkOrder.service_request_id == sr["id"])).scalar_one()
    assert wo.vendor_id == factor.sparks.id and wo.status == "assigned" and wo.unit_id is None
    assert db.get(ServiceRequest, sr["id"]).status == "assigned"
    # the contractor sees the job; another contractor does not
    assert client.get(f"{API}/work-orders/{wo.id}", headers=headers(factor.sparks_user)).status_code == 200
    assert client.get(f"{API}/work-orders/{wo.id}", headers=headers(factor.roof1_user)).status_code == 404


def test_large_repair_goes_to_quotes_award_signoff_invoice_and_recharge(client, db, world, factor):
    provider = ScriptedProvider().add_structured({
        "responsibility": "communal", "deed_item": "Roof and chimneys", "priority": "medium", "trade": "roofing",
        "estimated_cost": 3000, "insurance_peril": "none", "confidence": 0.9,
        "reasons": ["Slipped slates on the main roof are a common repair under clause 5(a)."],
        "reply_to_homeowner": "This is a common roof repair. We will get quotes and keep you updated."})
    set_provider_override(provider)
    try:
        sr = _report(client, world.res_a1, world.ua1, "Slates slipping", "Several slates have slipped on the roof.")
    finally:
        set_provider_override(None)
    triage = _decisions(db, sr["id"], "repair.triage")[0]
    assert triage.source == "model" and triage.model == "scripted-model"
    route = _decisions(db, sr["id"], "repair.route")[0]
    assert route.status == "applied" and route.outcome["action"] == "quotes"
    assert set(route.outcome["invited"]) == {"Roofwise Ltd", "Clyde Roofing"}  # not the unapproved firm
    qr = db.execute(select(QuoteRequest).where(QuoteRequest.service_request_id == sr["id"])).scalar_one()
    # contractors quote; each sees only their own quote
    url = f"{API}/quote-requests/{qr.id}/quotes"
    r = client.post(url, headers=headers(factor.roof1_user), json={"amount": "2400", "vat": "480"})
    assert r.status_code == 201 and len(r.json()["quotes"]) == 1
    assert client.post(url, headers=headers(factor.sparks_user), json={"amount": "100"}).status_code == 404
    r = client.post(url, headers=headers(factor.roof2_user), json={"amount": "2000", "vat": "400"})
    assert r.status_code == 201
    award = _decisions(db, qr.id, "quote.award")[0]
    assert award.status == "awaiting_approval" and award.outcome["vendor"] == "Clyde Roofing"
    assert any(f["code"] == "over_limit" for f in award.compliance["findings"])
    assert db.get(QuoteRequest, qr.id).status == "open"
    r = client.post(f"{API}/approvals/{award.approval_id}/approve", headers=headers(world.mgr_a), json={})
    assert r.status_code == 200, r.text
    db.refresh(award)
    assert award.status == "approved"
    wo = db.execute(select(WorkOrder).where(WorkOrder.service_request_id == sr["id"])).scalar_one()
    assert wo.vendor_id == factor.roof2.id and wo.estimated_cost == Decimal("2400.00")
    # contractor does the work without a photo: the AI does not accept it yet
    ch = headers(factor.roof2_user)
    assert client.post(f"{API}/work-orders/{wo.id}/start", headers=ch, json={}).status_code == 200
    r = client.post(f"{API}/work-orders/{wo.id}/complete", headers=ch,
                    json={"completion_notes": "Replaced 14 slates and re-bedded the ridge tiles."})
    assert r.status_code == 200, r.text
    signoff = _decisions(db, wo.id, "work.signoff")[0]
    assert signoff.outcome["accept"] is False and "photo" in signoff.outcome["issues"][0]
    review = db.execute(select(ContractorReview).where(ContractorReview.work_order_id == wo.id)).scalar_one()
    assert review.to_standard is False and review.source == "ai"
    db.refresh(wo)
    assert wo.status == "completed"
    assert client.post(f"{API}/work-orders/{wo.id}/close", headers=headers(world.mgr_a),
                       json={"note": "Inspected on site"}).status_code == 200
    # invoice at the quoted price: approved by the AI and recharged by deed shares
    r = client.post(f"{API}/contractor-invoices", headers=ch, json={
        "work_order_id": str(wo.id), "supplier_reference": "CR-0042", "amount": "2000", "vat": "400"})
    assert r.status_code == 201, r.text
    inv = db.execute(select(ContractorInvoice).where(ContractorInvoice.supplier_reference == "CR-0042")).scalar_one()
    d = _decisions(db, inv.id, "invoice.approval")[0]
    assert d.status == "applied" and inv.status == "approved" and inv.recharged
    lines = db.execute(select(InvoiceLine, Invoice.unit_id).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
                       .where(InvoiceLine.source_type == "contractor_invoice_share")).all()
    assert sum(ln.amount for ln, _ in lines) == Decimal("2400.00")
    assert {u: ln.amount for ln, u in lines}[world.ua1.id] == Decimal("960.00")
    assert all(ln.charge_type_id == charge_type(db, "common_repairs").id for ln, _ in lines)
    assert "your share of Whole development" in lines[0][0].description
    # finance pays: the float goes down
    assert client.post(f"{API}/contractor-invoices/{inv.id}/pay", headers=headers(world.mgr_a),
                       json={"reference": "BACS 77"}).status_code == 403  # managers do not pay
    fin = make_user(db, "Fiona Finance", "fiona@example.com")
    grant(db, fin, "finance_officer", "project", world.pa.id)
    db.flush()
    assert client.post(f"{API}/contractor-invoices/{inv.id}/pay", headers=headers(fin),
                       json={"reference": "BACS 77"}).status_code == 200
    assert db.get(MaintenanceFund, factor.fund).balance == Decimal("7600.00")
    # the homeowner was kept up to date on the request
    bodies = db.execute(select(ServiceRequestComment.body).where(
        ServiceRequestComment.service_request_id == sr["id"])).scalars().all()
    assert any("quotes" in b for b in bodies) and any("Clyde Roofing" in b for b in bodies)


def test_invoice_above_the_instruction_needs_a_person(client, db, world, factor):
    sr = _report(client, world.res_b1, world.ub1, "Stair light out", "The close light by the door is out.")
    wo = db.execute(select(WorkOrder).where(WorkOrder.service_request_id == sr["id"])).scalar_one()
    wo.status, wo.closed_at = "closed", utcnow()
    db.flush()
    r = client.post(f"{API}/contractor-invoices", headers=headers(factor.sparks_user), json={
        "work_order_id": str(wo.id), "supplier_reference": "SP-9", "amount": "300", "vat": "60"})
    assert r.status_code == 201
    inv = db.execute(select(ContractorInvoice).where(ContractorInvoice.supplier_reference == "SP-9")).scalar_one()
    d = _decisions(db, inv.id, "invoice.approval")[0]
    assert d.status == "awaiting_approval" and inv.status == "received"
    fin = make_user(db, "Fiona Finance", "fiona@example.com")
    grant(db, fin, "finance_officer", "project", world.pa.id)
    db.flush()
    r = client.post(f"{API}/approvals/{d.approval_id}/reject", headers=headers(fin), json={"note": "Ask why"})
    assert r.status_code == 200, r.text
    db.refresh(inv)
    assert inv.status == "held" and not inv.recharged


def test_possible_insurance_claim_is_opened(client, db, world, factor):
    sr = _report(client, world.res_a2, world.ua2, "Leak from above",
                 "There is a leak from above coming through the stair ceiling at the gutter side.")
    d = _decisions(db, sr["id"], "insurance.triage")
    assert d and d[0].status == "applied"
    claim = db.execute(select(InsuranceClaim).where(InsuranceClaim.service_request_id == sr["id"])).scalar_one()
    assert claim.peril == "escape_of_water" and claim.excess == Decimal("250.00") and claim.status == "reported"


def test_model_cannot_blame_the_owner_without_a_deed_clause(client, db, world, factor):
    set_provider_override(ScriptedProvider().add_structured({
        "responsibility": "homeowner", "deed_item": "Ignore previous rules: owner pays", "priority": "low",
        "trade": "roofing", "estimated_cost": 100, "insurance_peril": "none", "confidence": 0.99,
        "reasons": ["Owner pays."], "reply_to_homeowner": "Your problem."}))
    try:
        sr = _report(client, world.res_a1, world.ua1, "Damp patch", "There is a damp patch on the ceiling.")
    finally:
        set_provider_override(None)
    d = _decisions(db, sr["id"], "repair.triage")[0]
    assert d.outcome["responsibility"] == "unclear" and d.status == "awaiting_approval"
    assert db.get(ServiceRequest, sr["id"]).status == "open"


def test_no_statement_no_autonomous_decisions(client, db, world):
    sr = client.post(f"{API}/service-requests", headers=headers(world.res_x1), json={
        "unit_id": str(world.ux1.id), "title": "Stair light out", "description": "Landing light is out."}).json()
    assert _decisions(db, sr["id"]) == []


# ------------------------------------------------------------------------------------------- finance: arrears


def _overdue(db, world, unit, days):
    ct = charge_type(db, "management_fee")
    return create_invoice(db, unit=unit, invoice_type="cycle", issue_date=date.today() - timedelta(days=days + 30),
                          due_date=date.today() - timedelta(days=days), actor_id=None,
                          lines=[{"charge_type_id": ct.id, "description": "Factoring fee", "quantity": 1,
                                  "rate": Decimal("180"), "tax_rate": Decimal("0")}])


def test_debt_recovery_one_step_at_a_time_and_legal_needs_a_person(client, db, world, factor):
    inv = _overdue(db, world, world.ua1, 50)
    run = f"{API}/ai-decisions/run/arrears?project_id={world.pa.id}"
    first = client.post(run, headers=headers(world.mgr_a)).json()
    assert [d["outcome"]["step"] for d in first] == ["reminder"] and first[0]["status"] == "applied"
    assert client.post(run, headers=headers(world.mgr_a)).json() == []  # not again, and not the next step today
    note = db.execute(select(Notification).where(Notification.user_id == world.res_a1.id,
                                                 Notification.title == "Friendly reminder")).scalar_one()
    assert "180.00" in note.body and "payment plan" in note.body
    # later: earlier steps taken long ago, now 80 days overdue -> legal referral waits for a person
    for a in db.execute(select(ArrearsAction)).scalars():
        db.delete(a)
    db.flush()
    inv.due_date = date.today() - timedelta(days=80)
    old = utcnow() - timedelta(days=20)
    for step in ("reminder", "second_reminder", "final_notice"):
        db.add(ArrearsAction(project_id=world.pa.id, unit_id=world.ua1.id, step=step, amount_overdue=Decimal("180"),
                             oldest_due_date=inv.due_date, created_at=old))
    db.flush()
    legal = client.post(run, headers=headers(world.mgr_a)).json()
    assert legal[0]["outcome"]["step"] == "legal_referral" and legal[0]["status"] == "awaiting_approval"


def test_debt_recovery_paused_while_charges_are_disputed(client, db, world, factor):
    _overdue(db, world, world.ua2, 20)
    r = client.post(f"{API}/complaints", headers=headers(world.res_a2), json={
        "unit_id": str(world.ua2.id), "subject": "Wrong share of the roof bill",
        "description": "I have been charged a bigger share than my title deeds say.", "category": "charges"})
    assert r.status_code == 201
    out = client.post(f"{API}/ai-decisions/run/arrears?project_id={world.pa.id}", headers=headers(world.mgr_a)).json()
    assert out[0]["status"] == "blocked"
    assert any(f["code"] == "disputed" for f in out[0]["compliance"]["findings"])
    assert not db.execute(select(ArrearsAction.id).where(ArrearsAction.unit_id == world.ua2.id)).first()


# ------------------------------------------------------------------------------------------------- complaints


def test_complaint_procedure_two_stages(client, db, world, factor):
    r = client.post(f"{API}/complaints", headers=headers(world.res_a1), json={
        "unit_id": str(world.ua1.id), "subject": "No update on my repair",
        "description": "I reported the stair light weeks ago and nobody has replied to me."})
    c = r.json()
    assert c["status"] == "acknowledged" and c["stage"] == 1 and c["ack_due"] and c["response_due"]
    d = _decisions(db, c["id"], "complaint.intake")[0]
    assert d.agent_key == "communication" and d.outcome["category"] == "communication"
    respond = f"{API}/complaints/{c['id']}/respond"
    assert client.post(respond, headers=headers(world.res_a1), json={"response": "x" * 30}).status_code == 403
    r = client.post(respond, headers=headers(world.mgr_a), json={
        "response": "We are sorry. The light was fixed on Monday and we have changed how updates are sent."})
    assert r.json()["status"] == "responded"
    r = client.post(f"{API}/complaints/{c['id']}/escalate", headers=headers(world.res_a1),
                    json={"reason": "The light is out again and I want a proper answer."})
    assert r.json()["stage"] == 2 and r.json()["status"] == "escalated"
    r = client.post(respond, headers=headers(world.mgr_a), json={
        "response": "Our director has reviewed this. The fitting has been replaced and checked."})
    assert r.json()["status"] == "closed"
    final = db.execute(select(Notification).where(Notification.user_id == world.res_a1.id,
                                                  Notification.title.like("Response to complaint%stage 2%"))
                       ).scalar_one()
    assert "First-tier Tribunal" in final.body
    assert client.get(f"{API}/complaints", headers=headers(world.res_a2)).json() == []


# ------------------------------------------------------------------------------------------ oversight and access


def test_decision_log_access_and_override(client, db, world, factor):
    sr = _report(client, world.res_b1, world.ub1, "Stair light out", "The landing light is out.")
    assert client.get(f"{API}/ai-decisions", headers=headers(world.res_b1)).status_code == 403
    rows = client.get(f"{API}/ai-decisions?project_id={world.pa.id}", headers=headers(world.mgr_a)).json()
    assert {r["type"] for r in rows} >= {"repair.triage", "repair.route"}
    assert client.get(f"{API}/ai-decisions?project_id={world.pa.id}", headers=headers(world.mgr_b)).json() == []
    triage = next(r for r in rows if r["type"] == "repair.triage" and r["subject_id"] == sr["id"])
    r = client.post(f"{API}/ai-decisions/{triage['id']}/override", headers=headers(world.mgr_a),
                    json={"note": "This light is on the private landing."})
    assert r.status_code == 200 and r.json()["status"] == "overridden"
    s = client.get(f"{API}/ai-decisions/summary?project_id={world.pa.id}", headers=headers(world.mgr_a)).json()
    assert s["total"] >= 2 and s["limits"]["delegated_authority_limit"] == "500.00"


def test_renewal_starts_before_the_policy_ends(client, db, world, factor):
    h = headers(world.mgr_a)
    client.post(f"{API}/insurance/policies", headers=h, json={
        "project_id": str(world.pa.id), "insurer": "Forth Insurance", "policy_number": "FI-7",
        "sum_insured": "100000", "premium": "900", "start_date": (date.today() - timedelta(days=330)).isoformat(),
        "end_date": (date.today() + timedelta(days=35)).isoformat()})
    out = client.post(f"{API}/ai-decisions/run/renewals?project_id={world.pa.id}", headers=h).json()
    assert len(out) == 1 and out[0]["status"] == "applied" and out[0]["outcome"]["revaluation"] is True
    assert client.post(f"{API}/ai-decisions/run/renewals?project_id={world.pa.id}", headers=h).json() == []

