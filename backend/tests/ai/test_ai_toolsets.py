"""Every toolset end to end: all READ tools run for every role without internal errors, and every draft action type
prepares, confirms and executes through the real domain services with the confirming user's own context."""

import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.ai_tools import billing as billing_tools
from app.ai_tools import community, concierge, essential_services, household
from app.ai_tools import property as property_tools
from app.ai_tools.actions import ACTIONS
from app.ai_tools.base import ToolContext, ToolKind, run_tool
from app.core.utils import local_today, tz
from app.modules.billing import service as billing
from app.modules.community.models import CommunityIncident, EventRsvp, Notice, Poll
from app.modules.concierge.models import ConciergeRequest
from app.modules.essential_services.models import ServiceOrder, ServiceSubscription, SubscriptionPause
from app.modules.household.models import DomesticStaffUnitLink, HouseholdReminder
from app.modules.platform_core.service import project_timezone
from app.modules.property.models import ServiceRequest, WorkOrder
from app.orchestrator import approval_manager
from app.orchestrator.agent_registry import AGENTS
from app.orchestrator.models import AgentExecutionLog
from tests.factories import ctx_for, headers

API = "/api/v1"
D = Decimal
EXERCISED: set[str] = set()


#: The factor agents, plus the pillar toolsets this edition keeps in the backend but does not offer in chat.
TOOLSETS = {a.key: {t.name: t for t in a.tools} for a in AGENTS} | {
    m.__name__.rsplit(".", 1)[1]: {t.name: t for t in m.TOOLS}
    for m in (property_tools, community, essential_services, household, concierge, billing_tools)}


def run(db, user, agent, tool, args=None, unit=None):
    tctx = ToolContext(db=db, access=ctx_for(db, user), agent_key=agent, unit_id=unit.id if unit else None)
    res = run_tool(TOOLSETS[agent][tool], tctx, args or {})
    return res


def draft(db, user, agent, tool, args, unit=None):
    res = run(db, user, agent, tool, args, unit)
    assert res.ok, res.error
    assert res.label == "draft" and res.cards[0]["type"] == "draft"
    return res.data["draft_id"]


def confirm(db, user, draft_id):
    out = approval_manager.confirm_draft(db, ctx_for(db, user), uuid.UUID(draft_id))
    assert out.error is None, out.error.message
    EXERCISED.add(out.draft.action_type)
    return out.draft


def today(db, world):
    return local_today(project_timezone(db, world.pa))


@pytest.mark.parametrize("who", ["res_a1", "res_x1", "mgr_a", "owner", "admin", "helpdesk_tb", "desk", "guard"])
def test_every_read_tool_runs_cleanly_for_every_role(db, world, who):
    user = getattr(world, who)
    access = ctx_for(db, user)
    ran = 0
    for key, tools in TOOLSETS.items():
        for t in tools.values():
            if t.kind != ToolKind.READ or t.has_required_inputs or not access.has_permission_anywhere(t.permission):
                continue
            res = run(db, user, key, t.name)
            ran += 1
            assert res.ok or "unexpectedly" not in (res.error or ""), (key, t.name, res.error)
    errors = db.execute(select(AgentExecutionLog.tool_name, AgentExecutionLog.error).where(
        AgentExecutionLog.user_id == user.id, AgentExecutionLog.status == "error")).all()
    assert not [e for e in errors if "Error" in (e[1] or "")], errors  # no Python exceptions
    assert ran > 0 or who == "guard"


@pytest.fixture()
def shop(client, world):
    h = headers(world.mgr_a)
    templates = {str(d): [{"start": "10:00", "end": "12:00", "capacity": 2}] for d in range(7)}
    p = client.post(f"{API}/services/providers", headers=h, json={"name": "Fresh Co", "cutoff_time": "23:59",
                                                                  "slot_templates": templates}).json()
    for cat in ("daily_essentials", "home_cleaning"):
        assert client.post(f"{API}/services/providers/{p['id']}/assignments", headers=h, json={
            "project_id": str(world.pa.id), "category_code": cat}).status_code == 201
    milk = client.post(f"{API}/services/catalog", headers=h, json={
        "category_code": "daily_essentials", "provider_id": p["id"], "name": "Toned milk",
        "unit_of_measure": "litre", "price": "30", "lead_time_hours": 0}).json()
    cleaning = client.post(f"{API}/services/catalog", headers=h, json={
        "category_code": "home_cleaning", "provider_id": p["id"], "name": "Deep cleaning", "price": "500",
        "tax_rate": "18", "is_visit": True, "lead_time_hours": 2, "subscribable": False}).json()
    return {"milk": milk, "cleaning": cleaning}


def test_essential_services_drafts(db, world, shop):
    r = world.res_a1
    found = run(db, r, "essential_services", "search_service_catalog", {"query": "milk"})
    assert found.ok and [x["name"] for x in found.data] == ["Toned milk"]
    d1 = today(db, world) + timedelta(days=1)
    slots = run(db, r, "essential_services", "get_available_slots",
                {"catalog_item_id": shop["cleaning"]["id"], "day": str(d1)})
    assert slots.ok and slots.data[0]["available"]
    order = draft(db, r, "essential_services", "create_service_order_draft", {
        "items": [{"catalog_item_id": shop["cleaning"]["id"], "quantity": "1"}], "scheduled_date": str(d1),
        "slot_id": slots.data[0]["slot_id"]})
    assert D(db.get(approval_manager.ActionDraft, order).preview["total"]) == D("590.00")
    o = db.get(ServiceOrder, confirm(db, r, order).result_entity_id)
    assert o.total == D("590.00") and o.slot_id is not None
    sub_id = confirm(db, r, draft(db, r, "essential_services", "create_subscription_draft", {
        "catalog_item_id": shop["milk"]["id"], "quantity": "2", "frequency": "daily",
        "start_date": str(d1 + timedelta(days=1))})).result_entity_id
    assert db.get(ServiceSubscription, sub_id).status == "active"
    confirm(db, r, draft(db, r, "essential_services", "skip_next_delivery_draft", {"subscription_id": str(sub_id)}))
    confirm(db, r, draft(db, r, "essential_services", "set_vacation_mode_draft", {
        "start_date": str(d1 + timedelta(days=5)), "end_date": str(d1 + timedelta(days=7))}))
    confirm(db, r, draft(db, r, "essential_services", "pause_subscription_draft", {
        "subscription_id": str(sub_id), "start_date": str(d1 + timedelta(days=12))}))
    kinds = sorted(p.pause_type for p in db.execute(select(SubscriptionPause).where(
        SubscriptionPause.subscription_id == sub_id)).scalars())
    assert kinds == ["pause", "skip", "vacation"]
    # another resident cannot draft against this subscription
    res = run(db, world.res_a2, "essential_services", "pause_subscription_draft", {
        "subscription_id": str(sub_id), "start_date": str(d1 + timedelta(days=3))})
    assert not res.ok and "Not found" in res.error


def test_household_concierge_billing_drafts(client, db, world):
    r = world.res_a1
    rem = confirm(db, r, draft(db, r, "household", "create_household_reminder_draft", {
        "title": "Renew car insurance", "due_date": str(today(db, world) + timedelta(days=40)),
        "reminder_type": "insurance"}))
    assert db.get(HouseholdReminder, rem.result_entity_id).title == "Renew car insurance"
    bad = run(db, r, "household", "create_household_reminder_draft", {
        "title": "Card 4111111111111111", "due_date": str(today(db, world))})
    assert not bad.ok  # ID/card numbers are rejected by the domain schema
    staff = confirm(db, r, draft(db, r, "household", "add_domestic_staff_draft", {
        "full_name": "Sunita Devi", "staff_role": "maid", "start_time": "08:00", "end_time": "11:00"}))
    assert staff.result["gate_code"]
    seen = run(db, r, "household", "get_domestic_staff")
    assert seen.ok and "gate_code" not in seen.model_content() and staff.result["gate_code"] not in \
        seen.model_content()
    confirm(db, r, draft(db, r, "household", "revoke_staff_access_draft", {"staff_name": "sunita",
                                                                           "action": "suspend"}))
    assert db.get(DomesticStaffUnitLink, staff.result_entity_id).status == "suspended"

    cr = confirm(db, r, draft(db, r, "concierge", "create_concierge_request_draft", {
        "service_code": "courier_pickup", "details": [{"field": "destination", "value": "Mumbai"}]}))
    assert db.get(ConciergeRequest, cr.result_entity_id).status == "submitted"
    travel = confirm(db, r, draft(db, r, "concierge", "create_concierge_request_draft", {
        "service_code": "travel_booking", "details": [
            {"field": "from_city", "value": "Pune"}, {"field": "to_city", "value": "Goa"},
            {"field": "travel_date", "value": "2027-01-15"}, {"field": "travellers", "value": 2}]}))
    q = client.post(f"{API}/concierge/requests/{travel.result_entity_id}/quotes", headers=headers(world.desk),
                    json={"amount": "5000", "scope_description": "2 x 3AC"}).json()
    pending = run(db, r, "concierge", "get_pending_quotes")
    assert pending.ok and pending.data[0]["quote_id"] == q["id"] and "params_hash" not in pending.model_content()
    accepted = confirm(db, r, draft(db, r, "concierge", "approve_quote_draft", {"quote_id": q["id"]}))
    assert accepted.result["status"] == "accepted"
    assert run(db, world.res_a2, "concierge", "approve_quote_draft", {"quote_id": q["id"]}).ok is False

    billing.post_charge(db, unit_id=world.ua1.id, charge_code="misc", description="Key card", amount=D("200"),
                        source_type="test", source_id=uuid.uuid4(), actor_id=world.admin.id)
    dues = run(db, r, "billing", "get_my_dues")
    assert dues.ok and D(dues.data[0]["outstanding"]) > 0
    link = confirm(db, r, draft(db, r, "billing", "create_payment_link_draft", {}))
    assert link.result["sandbox"] is True and link.result["checkout_url"]


def test_community_and_property_drafts(client, db, world):
    zone = tz(project_timezone(db, world.pa))
    starts = datetime.combine(today(db, world) + timedelta(days=3), time(19), tzinfo=zone)
    ev = client.post(f"{API}/events", headers=headers(world.mgr_a), json={
        "project_id": str(world.pa.id), "title": "Movie night", "starts_at": starts.isoformat(),
        "ends_at": (starts + timedelta(hours=2)).isoformat(), "fee": "100"}).json()
    rs = confirm(db, world.res_a1, draft(db, world.res_a1, "community", "rsvp_event_draft", {
        "event_id": ev["id"], "attendees": 2}))
    assert db.get(EventRsvp, rs.result_entity_id).attendees == 2
    inc = confirm(db, world.res_a1, draft(db, world.res_a1, "community", "report_incident_draft", {
        "incident_type": "noise", "description": "Loud music after 11pm", "location": "Tower A lobby"}))
    assert db.get(CommunityIncident, inc.result_entity_id).unit_id == world.ua1.id
    m = world.mgr_a
    n = confirm(db, m, draft(db, m, "community", "create_notice_draft", {"title": "Lift maintenance",
                                                                         "body": "Lift B off on Sunday"}))
    assert db.get(Notice, n.result_entity_id).status == "published"
    p = confirm(db, m, draft(db, m, "community", "create_poll_draft", {
        "title": "Gym timings", "options": ["6-10", "5-11"], "closes_at": (starts + timedelta(days=2)).isoformat()}))
    assert db.get(Poll, p.result_entity_id).status in ("open", "scheduled")
    # residents cannot draft notices: the tool is not theirs
    assert not run(db, world.res_a1, "community", "create_notice_draft", {"title": "Hi", "body": "Hello"}).ok

    sr = confirm(db, world.res_a1, draft(db, world.res_a1, "property", "create_service_request_draft", {
        "title": "Tap leaking", "description": "Bathroom tap is leaking", "category_code": "plumbing"}))
    number = db.get(ServiceRequest, sr.result_entity_id).number
    wl = run(db, m, "property", "get_technician_workload")
    assert wl.ok and wl.label == "calculated"
    wo = confirm(db, m, draft(db, m, "property", "create_work_order_draft", {
        "title": "Replace tap washer", "service_request_reference": number,
        "assignee_user_id": str(world.tech.id)}))
    w = db.get(WorkOrder, wo.result_entity_id)
    assert w.assignee_user_id == world.tech.id and w.service_request_id == sr.result_entity_id
    confirm(db, m, draft(db, m, "property", "reassign_work_order_draft", {
        "work_order_reference": w.number, "assignee_user_id": str(world.tech2.id)}))
    db.refresh(w)
    assert w.assignee_user_id == world.tech2.id
    # a manager of another project cannot draft against this work order
    other = run(db, world.mgr_b, "property", "reassign_work_order_draft", {
        "work_order_reference": w.number, "assignee_user_id": str(world.tech.id)})
    assert not other.ok and "Not found" in other.error


def test_factor_tools_and_claim_draft(client, db, world):
    h = headers(world.mgr_a)
    assert client.post(f"{API}/service-statements", headers=h, json={
        "project_id": str(world.pa.id), "effective_from": str(today(db, world)), "management_fee": "45",
        "delegated_authority_limit": "500", "emergency_spend_limit": "1000", "quotes_required_above": "1000",
        "consultation_required_above": "5000"}).status_code == 201
    assert client.post(f"{API}/deed-responsibilities", headers=h, json={
        "project_id": str(world.pa.id), "item": "Windows of each flat", "keywords": ["window"],
        "responsibility": "homeowner", "deed_reference": "Deed of Conditions, clause 7(a)"}).status_code == 201
    r = world.res_a1
    info = run(db, r, "communication", "get_development_info")
    assert info.ok and info.data["statement"]["delegated_authority_limit"] == "500.00"
    why = run(db, r, "communication", "explain_repair_responsibility", {"description": "my window is cracked"})
    assert why.ok and why.data["responsibility"] == "homeowner" and "7(a)" in why.data["deed_reference"]
    none = run(db, r, "maintenance", "explain_repair_responsibility", {"description": "the moon"})
    assert none.ok and none.data["match"] is None
    future = run(db, r, "insurance", "report_insurance_claim_draft", {
        "peril": "storm", "description": "Slates blown off in the storm", "incident_date":
        str(today(db, world) + timedelta(days=3))})
    assert not future.ok
    claim = confirm(db, r, draft(db, r, "insurance", "report_insurance_claim_draft", {
        "peril": "storm", "description": "Slates blown off in the storm last night",
        "incident_date": str(today(db, world))}))
    assert claim.result["number"]
    assert run(db, r, "insurance", "get_insurance_claims").data[0]["peril"] == "storm"
    assert run(db, world.res_x1, "insurance", "get_insurance_claims").data == []
    overview = run(db, world.mgr_a, "compliance", "get_compliance_overview")
    assert overview.ok and overview.data["statement_version"] == 1
    assert not run(db, r, "compliance", "get_compliance_overview").ok  # homeowners do not see the decision log

def test_all_action_types_were_exercised():
    """Runs last in this module: every registered action type went through confirm → execute above (or in the
    framework tests: complaints). Amenity bookings and visitor passes are not offered in this edition's chat."""
    covered_elsewhere = {"community.book_amenity", "community.create_visitor_pass", "factoring.raise_complaint"}
    assert set(ACTIONS) - EXERCISED - covered_elsewhere == set()


def test_no_drafts_without_tools(db, world):
    assert db.execute(select(func.count()).select_from(approval_manager.ActionDraft)).scalar_one() == 0
