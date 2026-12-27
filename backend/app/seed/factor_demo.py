"""Synthetic property factor demo ("Demo Gardens", Glasgow).

    python -m app.seed.factor_demo            # needs an empty, migrated database
    DEMO_PASSWORD=... python -m app.seed.factor_demo

Like the residential demo seed, everything goes through the public API, in-process, as the person who would do it:
homeowners report their own repairs (and the agents triage them), contractors quote and invoice from their own
logins, finance records payments. One database transaction: if anything fails, nothing is written.

All names, emails, firms and policy numbers are synthetic (@example.com). The factor's name and colours are neutral
placeholders: change them under the company settings.
"""

from __future__ import annotations

import os
import random
import sys
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import session_factory
from app.core.security import hash_password
from app.core.utils import local_today
from app.seed.demo import Ctx, SeedError, _client_for

DEFAULT_PASSWORD = "DemoFactor#2026"
FIRST = ["Ailsa", "Callum", "Eilidh", "Fraser", "Isla", "Lewis", "Morag", "Niamh", "Ross", "Skye", "Euan", "Kirsty",
         "Hamish", "Rhona", "Struan", "Catriona", "Duncan", "Fiona", "Gregor", "Mhairi", "Ruaridh", "Shona", "Alasdair"]
LAST = ["MacLeod", "Campbell", "Stewart", "Murray", "Robertson", "Fraser", "Grant", "Ross", "Sinclair", "Munro",
        "Henderson", "Paterson", "Docherty", "McKenzie", "Gillespie", "Baird"]
CONTRACTORS = [
    # key, name, trades, approved, insurance expiry offset (days)
    ("roofwise", "Roofwise Roofing Ltd", ["roofing", "gutters"], True, 300),
    ("kelvin", "Kelvin Slaters & Roofers", ["roofing", "gutters"], True, 200),
    ("clyde", "Clyde Electrical Services", ["common_lighting", "electrical", "door_entry"], True, 250),
    ("greenway", "Greenway Grounds Care", ["grounds"], True, 180),
    ("sparkle", "Sparkle Stair Cleaning", ["cleaning", "stairwell"], True, 330),
    ("forth", "Forth Building Services", ["general", "stairwell", "roofing", "civil", "plumbing"], True, 140),
    ("quickfix", "Quickfix Property Repairs", ["roofing", "general"], False, -20),
]


def _name(rng: random.Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def _setup(c: Ctx) -> None:
    c.call("POST", "/setup/initialize", None, {
        "company": {"name": "Demo Property Factors", "company_type": "property_factor", "contact_email": "office@example.com",
                    "brand_primary": "#1d3b4f", "brand_accent": "#b5895a", "currency": "GBP", "locale": "en-GB",
                    "timezone": "Europe/London", "financial_year_start_month": 4},
        "admin_full_name": "Demo Administrator", "admin_email": "admin@example.com", "admin_password": c.password})
    c.users["admin"] = c.user("admin@example.com")


def _development(c: Ctx, floors: int, per_floor: int) -> None:
    a = c.users["admin"]
    p = c.call("POST", "/projects", a, {"name": "Demo Gardens", "code": "DEMOGDN", "address": "1-2 Sample Street",
                                        "city": "Glasgow", "state": "Scotland", "country": "United Kingdom",
                                        "handover_date": str(c.today - timedelta(days=3650))})
    c.project_id = p["id"]
    c.call("PATCH", f"/projects/{c.project_id}/settings", a, {"billing": {"late_fee": {"enabled": False},
                                                                          "adhoc_billing_mode": "consolidated"}})
    flat = c.call("POST", "/unit-types", a, {"name": "2 bedroom flat", "category": "apartment", "bedrooms": 2})["id"]
    for block in (1, 2):
        c.towers[str(block)] = c.call("POST", f"/projects/{c.project_id}/towers", a, {
            "name": f"Block {block} ({block} Sample Street)", "code": f"B{block}", "floors_count": floors})["id"]
        for floor in range(floors):
            for n in range(1, per_floor + 1):
                c.units.append(c.call("POST", "/units", a, {
                    "project_id": c.project_id, "tower_id": c.towers[str(block)], "unit_number": f"B{block}-{floor}/{n}",
                    "unit_type_id": flat, "floor": floor, "carpet_area": "70", "super_area": "80"}))
    c.log.append(f"Development Demo Gardens, Glasgow: 2 blocks, {len(c.units)} flats")


def _people(c: Ctx) -> None:
    a = c.users["admin"]
    for key, name, role, scope in [("director", "Dana Director", "owner", "company"),
                                   ("manager", "Morven Manager", "facility_manager", "project"),
                                   ("finance", "Fergus Finance", "finance_officer", "project")]:
        c.call("POST", "/users", a, {"full_name": name, "email": f"{key}@example.com", "password": c.password,
                                     "send_invite": False, "role_key": role, "scope_type": scope,
                                     "scope_id": None if scope == "company" else c.project_id})
        c.users[key] = c.user(f"{key}@example.com")
    c.vendors: dict[str, dict] = {}  # type: ignore[attr-defined]
    for key, name, trades, approved, expiry in CONTRACTORS:
        v = c.call("POST", "/vendors", a, {"name": name, "services": trades, "email": f"{key}@example.com",
                                           "is_approved": approved, "insurance_expiry": str(c.today + timedelta(days=expiry))})
        c.vendors[key] = v  # type: ignore[attr-defined]
        if approved:
            c.call("POST", "/users", a, {"full_name": f"{name} (office)", "email": f"{key}@example.com", "password": c.password,
                                         "send_invite": False, "role_key": "contractor", "scope_type": "project",
                                         "scope_id": c.project_id, "staff_type": "contractor", "vendor_id": v["id"]})
            c.users[key] = c.user(f"{key}@example.com")
    c.users["contractor"] = c.users["clyde"]
    c.log.append(f"Contractors: {len(CONTRACTORS)} firms ({sum(1 for x in CONTRACTORS if x[3])} approved, with logins)")


def _owners(c: Ctx) -> None:
    from app.modules.platform_core.models import User

    a = c.users["admin"]
    since = str(c.today - timedelta(days=1500))
    for i, u in enumerate(c.units):
        uid = u["id"]
        if i == 0:
            c.call("POST", f"/units/{uid}/ownerships", a, {"full_name": "Hannah Homeowner", "email": "homeowner@example.com",
                                                          "from_date": since, "send_invite": False})
            c.occupant[uid] = c.users["homeowner"] = c.user("homeowner@example.com")
            continue
        let = c.rng.random() < 0.2
        c.call("POST", f"/units/{uid}/ownerships", a, {"full_name": _name(c.rng), "email": f"owner{i}@example.com",
                                                      "from_date": since, "resides": not let, "send_invite": False})
        owner = c.user(f"owner{i}@example.com")
        if let:
            c.call("POST", "/tenancies", owner, {"unit_id": uid, "full_name": _name(c.rng), "email": f"tenant{i}@example.com",
                                                 "lease_start": str(c.today - timedelta(days=c.rng.randint(30, 400)))})
            c.occupant[uid] = c.user(f"tenant{i}@example.com")
        else:
            c.occupant[uid] = owner
        c.users.setdefault(f"owner{i}", owner)
    c.db.execute(update(User).where(User.id == c.users["homeowner"].id).values(password_hash=hash_password(c.password)))
    c.log.append(f"Homeowners: {len(c.units)} flats owned, {sum(1 for k in c.occupant.values() if k.email.startswith('tenant'))} let")


def _deeds_and_statement(c: Ctx) -> None:
    m, pid = c.users["manager"], c.project_id
    every = [u["id"] for u in c.units]
    whole = c.call("POST", "/cost-groups", m, {
        "project_id": pid, "code": "development", "name": "Whole development", "deed_reference": "Deed of Conditions, clause 3",
        "shares": [{"unit_id": u, "share": _share(len(every), i)} for i, u in enumerate(every)]})
    groups = {"development": whole["id"]}
    for block, tower_id in c.towers.items():
        flats = [u["id"] for u in c.units if u["tower_id"] == tower_id]
        groups[block] = c.call("POST", "/cost-groups", m, {
            "project_id": pid, "tower_id": tower_id, "code": f"block_{block}", "name": f"Block {block} common close",
            "deed_reference": f"Deed of Conditions, clause 4({block})",
            "shares": [{"unit_id": u, "share": _share(len(flats), i)} for i, u in enumerate(flats)]})["id"]
    items = [
        ("Roofs, chimneys and roof coverings", ["roof", "slate", "chimney", "skylight", "flashing"], "communal", "development", "5(a)",
         "Shared by all owners in the development in equal shares."),
        ("Gutters, rhones and downpipes", ["gutter", "rhone", "downpipe", "rone"], "communal", "development", "5(b)", None),
        ("Common close and stair", ["stair", "close", "landing", "bannister", "handrail"], "communal", None, "5(c)",
         "Shared by the owners in that block."),
        ("Common stair and close lighting", ["stair light", "landing light", "close light", "lights in the close", "lights in the stair"],
         "communal", None, "5(d)", None),
        ("Main door and door entry system", ["main door", "entry system", "door entry", "buzzer", "intercom", "controlled entry"],
         "communal", None, "5(e)", None),
        ("Back green, gardens and bin stores", ["garden", "back green", "grass", "hedge", "tree", "bin store", "landscap"],
         "communal", "development", "6", "Grounds maintenance is shared by all owners."),
        ("Windows and window frames of each flat", ["window", "glazing", "window frame", "sash"], "homeowner", None, "7(a)",
         "Each owner maintains the windows of their own flat."),
        ("Pipes and wiring serving only one flat", ["my boiler", "boiler", "radiator", "my sink", "my toilet", "shower", "socket in my"],
         "homeowner", None, "7(b)", "Anything that serves only your flat is your own responsibility."),
        ("Each flat's own front door", ["flat door", "my front door", "door to my flat"], "homeowner", None, "7(c)", None),
    ]
    for item, kws, who, group, clause, why in items:
        c.call("POST", "/deed-responsibilities", m, {
            "project_id": pid, "item": item, "keywords": kws, "responsibility": who,
            "cost_group_id": groups.get(group) if group else None, "deed_reference": f"Deed of Conditions, clause {clause}",
            "explanation": why})
    c.groups = groups  # type: ignore[attr-defined]
    c.call("POST", "/service-statements", m, {
        "project_id": pid, "effective_from": str(c.today - timedelta(days=200)),
        "services_text": "We arrange common repairs and maintenance of the roofs, gutters, common closes, lighting, door entry "
                         "and the back green; regular stair cleaning and grounds care; the common buildings insurance; and "
                         "we keep the maintenance funds and accounts. We visit the development every month.",
        "management_fee": "15.00", "fee_frequency": "monthly", "delegated_authority_limit": "500",
        "emergency_spend_limit": "1000", "quotes_required_above": "1000", "quotes_required": 2,
        "consultation_required_above": "5000", "insurance_summary": "Common buildings insurance for the whole development, "
                                                                   "excess £250 per claim (£1,000 for subsidence)."})
    c.log.append(f"Title deeds: {len(groups)} cost groups, {len(items)} responsibility items; Written Statement v1 published")


def _share(n: int, i: int) -> str:
    """Equal shares to six places that add up to exactly 1."""
    base = (Decimal(1) / n).quantize(Decimal("0.000001"))
    rest = Decimal(1) - base * n
    return str(base + rest if i == 0 else base)


def _money(c: Ctx) -> None:
    m, f, pid = c.users["manager"], c.users["finance"], c.project_id
    flt = c.call("POST", "/funds", f, {"project_id": pid, "name": "Development float", "kind": "float",
                                       "cost_group_id": c.groups["development"]})  # type: ignore[attr-defined]
    sink = c.call("POST", "/funds", f, {"project_id": pid, "name": "Major works sinking fund", "kind": "sinking",
                                        "cost_group_id": c.groups["development"], "target_balance": "40000"})  # type: ignore[attr-defined]
    c.call("POST", f"/funds/{flt['id']}/movements", f, {"kind": "contribution", "direction": "in", "amount": "6000",
                                                        "description": "Owners' float (£250 per flat)"})
    c.call("POST", f"/funds/{sink['id']}/movements", f, {"kind": "contribution", "direction": "in", "amount": "18500",
                                                         "description": "Balance brought forward"})
    year = c.today.year if c.today.month >= 4 else c.today.year - 1
    b = c.call("POST", "/budgets", f, {
        "project_id": pid, "label": f"{year}/{str(year + 1)[2:]}", "period_start": str(date(year, 4, 1)),
        "period_end": str(date(year + 1, 3, 31)),
        "explanation": "Based on last year's costs with 4% inflation; gutter clearing moves to twice a year after the overflow last winter.",
        "lines": [{"category": "cleaning", "amount": "3600", "explanation": "Fortnightly stair cleaning, both blocks"},
                  {"category": "grounds", "amount": "2400", "explanation": "Grass cutting April to October, hedges twice"},
                  {"category": "gutters", "amount": "900", "explanation": "Gutter clearing twice a year"},
                  {"category": "common_lighting", "amount": "600", "explanation": "Lamps and emergency lighting tests"},
                  {"category": "roofing", "amount": "1500", "explanation": "Reactive roof repairs"},
                  {"category": "repairs", "amount": "1200", "explanation": "Other common repairs"}]})
    c.call("POST", f"/budgets/{b['id']}/status", f, {"status": "proposed"})
    c.call("POST", f"/budgets/{b['id']}/status", m, {"status": "approved"})
    c.call("POST", "/insurance/policies", m, {
        "project_id": pid, "insurer": "Caledonia Mutual (demo)", "broker": "Saltire Brokers (demo)", "policy_number": "DEMO-CM-20417",
        "cover": "Common buildings insurance, reinstatement basis", "sum_insured": "4250000", "premium": "5880", "excess": "250",
        "start_date": str(c.today - timedelta(days=320)), "end_date": str(c.today + timedelta(days=45)),
        "valuation_date": str(c.today - timedelta(days=1600))})
    # factoring fees: monthly cycles; most owners pay, a few are behind
    c.call("POST", "/billing/charge-rules", m, {"project_id": pid, "charge_type_code": "management_fee", "name": "Factoring fee",
                                                 "basis": "flat", "rate": "15.00", "tax_rate": "0",
                                                 "effective_from": str(c.today - timedelta(days=400))})
    c.call("POST", "/billing/charge-rules", m, {"project_id": pid, "charge_type_code": "buildings_insurance",
                                                 "name": "Buildings insurance", "basis": "flat", "rate": "20.42", "tax_rate": "0",
                                                 "effective_from": str(c.today - timedelta(days=400))})
    from app.modules.billing.models import Invoice

    first = c.today.replace(day=1)
    starts = []
    for k in (3, 2, 1, 0):
        y, mo = first.year, first.month - k
        while mo <= 0:
            y, mo = y - 1, mo + 12
        starts.append(date(y, mo, 1))
    behind = {str(c.units[0]["id"]): 2, str(c.units[5]["id"]): 3, str(c.units[9]["id"]): 1}
    paid = 0
    for idx, start in enumerate(starts):
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        due = start + timedelta(days=14)
        cycle = c.call("POST", "/billing/cycles", m, {"project_id": pid, "period_start": str(start), "period_end": str(end),
                                                       "due_date": str(due)})
        c.call("POST", f"/billing/cycles/{cycle['id']}/generate", m)
        if start == first:
            continue
        months_left = len(starts) - 1 - idx
        for inv in c.db.execute(select(Invoice).where(Invoice.billing_cycle_id == uuid.UUID(cycle["id"]))).scalars():
            if behind.get(str(inv.unit_id), 0) >= months_left:
                continue
            c.call("POST", "/billing/payments/offline", f, {
                "unit_id": str(inv.unit_id), "amount": str(inv.total), "paid_on": str(min(c.today, due - timedelta(days=c.rng.randint(0, 10)))),
                "method": "bank_transfer", "reference": f"DEMO{c.rng.randint(100000, 999999)}"})
            paid += 1
    c.log.append(f"Finance: 2 funds, approved budget, insurance renewing in 45 days, 4 monthly fee cycles, {paid} payments")


def _repairs(c: Ctx) -> None:
    from app.modules.factoring.models import AiDecision

    h = c.users["homeowner"]
    others = [(uid, p) for uid, p in c.occupant.items() if p.id != h.id]
    first = str(c.units[0]["id"])

    def report(person, unit_id, title, text):
        return c.call("POST", "/service-requests", person, {"unit_id": unit_id, "title": title, "description": text})

    light = report(h, first, "Stair light out", "The landing light on the top floor of the close has been out for two nights.")
    report(h, first, "Cracked window", "The bedroom window of my flat has a crack across the bottom pane.")
    u, p = others[2 % len(others)]
    report(p, u, "Slates slipping on the roof", "Two slates have slipped above the rear bedroom and one is hanging over the gutter.")
    u, p = others[5 % len(others)]
    report(p, u, "Leak from above", "There is a leak from above coming through the close ceiling after the storm. Water is dripping.")
    u, p = others[8 % len(others)]
    report(p, u, "Back green overgrown", "The grass on the back green has not been cut for weeks and the hedge is blocking the path.")
    u, p = others[10 % len(others)]
    report(p, u, "Buzzer not working", "The door entry buzzer for my flat does not open the main door.")
    # the stair light was instructed within the limit: the contractor completes it and invoices
    from app.modules.property.models import WorkOrder

    wo = c.db.execute(select(WorkOrder).where(WorkOrder.service_request_id == uuid.UUID(light["id"]))).scalar_one_or_none()
    if wo is not None and wo.vendor_id is not None:
        sparks = c.users["clyde"]
        c.call("POST", f"/work-orders/{wo.id}/start", sparks, {})
        c.call("POST", f"/work-orders/{wo.id}/complete", sparks, {
            "completion_notes": "Replaced the LED bulkhead fitting on the top landing and tested the timer.", "actual_cost": "96"})
        c.call("POST", f"/work-orders/{wo.id}/close", c.users["manager"], {"note": "Checked on the monthly visit"})
        c.call("POST", "/contractor-invoices", sparks, {"work_order_id": str(wo.id), "supplier_reference": "CES-1043",
                                                        "description": "Replace landing light fitting", "amount": "80", "vat": "16"})
    # a larger job: the manager asks for quotes, two roofers quote, the AI recommends; above £5,000 the owners are consulted
    qr = c.call("POST", "/quote-requests", c.users["manager"], {
        "project_id": c.project_id, "title": "Re-slate rear roof pitch, Block 2",
        "scope": "Strip and re-slate the rear pitch of Block 2 with natural slate, renew lead flashings and ridge.",
        "category": "roofing", "quotes_needed": 2, "vendor_ids": [c.vendors["roofwise"]["id"], c.vendors["kelvin"]["id"]],  # type: ignore[attr-defined]
        "due_date": str(c.today + timedelta(days=12)), "cost_group_id": c.groups["development"],  # type: ignore[attr-defined]
        "estimated_cost": "8000"})
    c.call("POST", f"/quote-requests/{qr['id']}/quotes", c.users["roofwise"], {"amount": "7250", "vat": "1450", "timescale_days": 10})
    c.call("POST", f"/quote-requests/{qr['id']}/quotes", c.users["kelvin"], {"amount": "6900", "vat": "1380", "timescale_days": 14})
    n = c.db.execute(select(AiDecision.id)).all()
    c.log.append(f"Repairs: 6 homeowner reports and 1 quotation request; the agents took {len(n)} decisions")


def _complaints(c: Ctx) -> None:
    u, p = next((uid, person) for uid, person in list(c.occupant.items())[6:] if person.email.startswith("owner"))
    c.call("POST", "/complaints", p, {"unit_id": u, "subject": "No reply about the bin store",
                                      "description": "I reported the broken bin store door three weeks ago and nobody has replied to me."})
    c.log.append("Complaints: 1 stage 1 complaint, acknowledged by the Communication agent")


def _jobs(c: Ctx) -> None:
    from app.workers.jobs import run_job

    for name in ("property.sla", "factor.arrears", "factor.insurance_renewals"):
        with c.db.begin_nested():
            run_job(name, db=c.db)


def seed(db: Session, *, password: str = DEFAULT_PASSWORD, floors: int = 3, per_floor: int = 2, rng_seed: int = 11) -> list[str]:
    """Populate an empty database. The caller owns the transaction (commit or roll back)."""
    from app.core.db import get_db
    from app.main import app
    from app.modules.platform_core.service import get_company

    if get_company(db) is not None:
        raise SeedError("This database is already set up; the demo seed only runs on an empty database.")
    settings = get_settings()
    limits = settings.rate_limit_enabled
    settings.rate_limit_enabled = False
    previous = app.dependency_overrides.get(get_db)
    client = _client_for(db)
    try:
        c = Ctx(db=db, client=client, rng=random.Random(rng_seed), today=local_today("Europe/London"), password=password)
        _setup(c)
        _development(c, floors, per_floor)
        _people(c)
        _owners(c)
        _deeds_and_statement(c)
        _money(c)
        _repairs(c)
        _complaints(c)
        _jobs(c)
        return c.log
    finally:
        settings.rate_limit_enabled = limits
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous


LOGINS: list[tuple[str, Any]] = [
    ("Factor director", "director@example.com"), ("Property manager", "manager@example.com"),
    ("Finance officer", "finance@example.com"), ("Homeowner", "homeowner@example.com"),
    ("Contractor", "clyde@example.com"), ("Roofer", "roofwise@example.com"), ("Super admin", "admin@example.com")]


def main() -> int:
    password = os.environ.get("DEMO_PASSWORD") or DEFAULT_PASSWORD
    if len(password) < 10:
        print("DEMO_PASSWORD must be at least 10 characters", file=sys.stderr)
        return 2
    db = session_factory()()
    try:
        log = seed(db, password=password)
        db.commit()
    except SeedError as e:
        db.rollback()
        print(f"Seed failed, nothing was written: {e}", file=sys.stderr)
        return 1
    finally:
        db.close()
    print("Demo Gardens seeded (synthetic data):")
    for line in log:
        print(f"  - {line}")
    print("\nLogins (password: the DEMO_PASSWORD you set, default shown in README):")
    for role, email in LOGINS:
        print(f"  {role:17} {email}")
    if not get_settings().demo_mode:
        print("\nSet DEMO_MODE=true so the app shows the DEMO DATA badge.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
