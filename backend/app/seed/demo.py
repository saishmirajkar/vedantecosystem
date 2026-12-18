"""Synthetic "Demo Residency" seed.

    python -m app.seed.demo            # needs an empty, migrated database
    DEMO_PASSWORD=... python -m app.seed.demo

Everything is created through the public HTTP API, in-process, as the user who would do it in real life (residents
raise their own requests, the manager triages, the guard logs entries), so every row passes the same validation,
permission checks, billing, notifications and audit as production. The whole seed runs in ONE database transaction
(each API call in a savepoint): if anything fails, nothing is written.

All people, phone numbers and emails are synthetic (@example.com). Run with DEMO_MODE=true so the UI shows the
DEMO DATA badge.
"""

from __future__ import annotations

import os
import random
import sys
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db, session_factory
from app.core.security import create_access_token, hash_password
from app.core.utils import local_today, money, tax_of, utcnow

DEFAULT_PASSWORD = "DemoResidency#2026"
FIRST = ["Aarav", "Aditi", "Arjun", "Ananya", "Dev", "Diya", "Ishaan", "Kavya", "Kabir", "Meera", "Nikhil", "Nisha",
         "Rohan", "Sanya", "Vihaan", "Zara", "Farhan", "Leela", "Omar", "Priya", "Samuel", "Tara", "Neel", "Ira"]
LAST = ["Mehta", "Iyer", "Kapoor", "Rao", "Shah", "Menon", "Gill", "Das", "Nair", "Joshi", "Khan", "Pillai",
        "Bose", "Verma", "Fernandes", "Reddy", "Sethi", "Kulkarni"]
REQUESTS = [
    ("plumbing", "Kitchen sink leaking", "Water dripping under the kitchen sink since morning."),
    ("plumbing", "Low water pressure in bathroom", "Shower pressure is very low on all taps."),
    ("electrical", "Bedroom light not working", "Ceiling light in the master bedroom does not switch on."),
    ("electrical", "Power socket sparking", "Socket near the TV sparked when plugging in."),
    ("carpentry", "Wardrobe door hinge broken", "Left wardrobe door has come off its hinge."),
    ("civil", "Crack in balcony wall", "Hairline crack has appeared on the balcony wall."),
    ("waterproofing", "Seepage on bedroom ceiling", "Damp patch on the ceiling after the rain."),
    ("painting", "Paint peeling in living room", "Paint is peeling near the window."),
    ("hvac", "AC not cooling", "Split AC in the living room blows warm air."),
    ("pest_control", "Cockroaches in kitchen", "Need pest control treatment for the kitchen."),
    ("intercom", "Intercom not ringing", "Intercom handset gets no calls from the gate."),
    ("housekeeping", "Corridor not cleaned", "Corridor outside the flat has not been mopped for two days."),
]


class SeedError(RuntimeError):
    pass


@dataclass
class Ctx:
    db: Session
    client: TestClient
    rng: random.Random
    today: date
    password: str
    users: dict[str, Any] = field(default_factory=dict)  # key -> User
    units: list[dict[str, Any]] = field(default_factory=list)
    occupant: dict[str, Any] = field(default_factory=dict)  # unit_id -> occupying User
    project_id: str = ""
    towers: dict[str, str] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)

    def call(self, method: str, path: str, who: Any, json: Any = None, params: dict | None = None,
             expect: tuple[int, ...] = (200, 201, 202, 204)) -> Any:
        headers = {"Authorization": f"Bearer {create_access_token(who.id)}"} if who is not None else {}
        r = self.client.request(method, f"/api/v1{path}", headers=headers, json=json, params=params)
        if r.status_code not in expect:
            raise SeedError(f"{method} {path} -> {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None

    def user(self, email: str):
        from app.modules.platform_core.models import User

        return self.db.execute(select(User).where(User.email == email)).scalar_one()


def _name(rng: random.Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


# ======================================================================================================== steps

def _setup(c: Ctx) -> None:
    c.call("POST", "/setup/initialize", None, {
        "company": {"name": "Vedant Developers and Builders", "company_type": "developer", "contact_email": "office@example.com",
                    "brand_primary": "#171715", "brand_accent": "#c3dd1f"},
        "admin_full_name": "Demo Administrator", "admin_email": "admin@example.com", "admin_password": c.password})
    c.users["admin"] = c.user("admin@example.com")


def _property(c: Ctx, floors: int, per_floor: int) -> None:
    a = c.users["admin"]
    p = c.call("POST", "/projects", a, {
        "name": "Demo Residency", "code": "DEMO", "address": "1 Sample Avenue", "city": "Pune", "state": "Maharashtra",
        "country": "India", "handover_date": str(c.today - timedelta(days=420)), "dlp_start": str(c.today - timedelta(days=420)),
        "dlp_end": str(c.today + timedelta(days=1400))})
    c.project_id = p["id"]
    c.call("PATCH", f"/projects/{c.project_id}/settings", a, {
        "billing": {"late_fee": {"enabled": True, "fee_type": "percent", "value": "2.00", "grace_days": 15}}})
    for code in ("A", "B", "C"):
        c.towers[code] = c.call("POST", f"/projects/{c.project_id}/towers", a,
                                {"name": f"Tower {code}", "code": code, "floors_count": floors})["id"]
    t2 = c.call("POST", "/unit-types", a, {"name": "2 BHK", "category": "apartment", "bedrooms": 2})["id"]
    t3 = c.call("POST", "/unit-types", a, {"name": "3 BHK", "category": "apartment", "bedrooms": 3})["id"]
    for code, tower_id in c.towers.items():
        for floor in range(1, floors + 1):
            for n in range(1, per_floor + 1):
                big = n > per_floor // 2
                area = Decimal("1250") if big else Decimal("950")
                c.units.append(c.call("POST", "/units", a, {
                    "project_id": c.project_id, "tower_id": tower_id, "unit_number": f"{code}-{floor:02d}{n:02d}",
                    "unit_type_id": t3 if big else t2, "floor": floor, "carpet_area": str(area),
                    "super_area": str(area * Decimal("1.3")), "facing": c.rng.choice(["east", "west", "north", "south"])}))
    c.log.append(f"Project Demo Residency: 3 towers, {len(c.units)} units")


def _staff(c: Ctx) -> None:
    a = c.users["admin"]
    people = [
        ("owner", "Olivia Developer", "owner", "company", None, None, []),
        ("manager", "Manish Facility", "facility_manager", "project", c.project_id, None, []),
        ("gate", "Gopal Gate", "security", "project", c.project_id, "security", []),
        ("desk", "Dina Concierge", "concierge_staff", "project", c.project_id, "concierge", []),
    ]
    for key, name, role, scope, scope_id, staff_type, skills in people:
        body = {"full_name": name, "email": f"{key}@example.com", "password": c.password, "send_invite": False,
                "role_key": role, "scope_type": scope, "scope_id": scope_id}
        if staff_type:
            body |= {"staff_type": staff_type, "skills": skills}
        c.call("POST", "/users", a, body)
        c.users[key] = c.user(f"{key}@example.com")


def _occupancy(c: Ctx) -> None:
    from app.modules.platform_core.models import User

    a = c.users["admin"]
    since = str(c.today - timedelta(days=400))
    demo_resident_unit = c.units[0]["id"]
    demo_tenant_unit = c.units[len(c.units) // 3 + 5]["id"]
    for i, u in enumerate(c.units):
        uid = u["id"]
        if uid == demo_resident_unit:
            c.call("POST", f"/units/{uid}/ownerships", a, {"full_name": "Riya Resident", "email": "resident@example.com",
                                                          "phone": "+910000000101", "from_date": since, "send_invite": False})
            c.occupant[uid] = c.users["resident"] = c.user("resident@example.com")
            continue
        if uid == demo_tenant_unit:
            c.call("POST", f"/units/{uid}/ownerships", a, {"full_name": _name(c.rng), "email": f"owner{i}@example.com",
                                                          "from_date": since, "resides": False, "send_invite": False})
            c.call("POST", "/tenancies", c.user(f"owner{i}@example.com"), {"unit_id": uid, "full_name": "Tanvi Tenant", "email": "tenant@example.com",
                                            "phone": "+910000000202", "lease_start": str(c.today - timedelta(days=200))})
            c.occupant[uid] = c.users["tenant"] = c.user("tenant@example.com")
            continue
        roll = c.rng.random()
        if roll < 0.12:
            continue  # vacant
        tenanted = roll > 0.85
        c.call("POST", f"/units/{uid}/ownerships", a, {"full_name": _name(c.rng), "email": f"owner{i}@example.com",
                                                      "from_date": since, "resides": not tenanted, "send_invite": False})
        if tenanted:
            # the owner onboards their own tenant (a manager-created tenancy would wait for the owner's approval)
            c.call("POST", "/tenancies", c.user(f"owner{i}@example.com"), {"unit_id": uid, "full_name": _name(c.rng), "email": f"tenant{i}@example.com",
                                            "lease_start": str(c.today - timedelta(days=c.rng.randint(30, 300)))})
            c.occupant[uid] = c.user(f"tenant{i}@example.com")
        else:
            c.occupant[uid] = c.user(f"owner{i}@example.com")
    pw = hash_password(c.password)
    for key in ("resident", "tenant"):
        c.db.execute(update(User).where(User.id == c.users[key].id).values(password_hash=pw))
    c.log.append(f"Occupied units: {len(c.occupant)} of {len(c.units)}")


def _billing(c: Ctx, months: int) -> None:
    from app.modules.billing.models import Invoice

    m = c.users["manager"]
    c.call("POST", "/billing/charge-rules", m, {"project_id": c.project_id, "charge_type_code": "maintenance",
                                                 "name": "Maintenance", "basis": "per_sqft_carpet", "rate": "3.50",
                                                 "tax_rate": "18", "effective_from": str(c.today - timedelta(days=400))})
    c.call("POST", "/billing/charge-rules", m, {"project_id": c.project_id, "charge_type_code": "sinking_fund",
                                                 "name": "Sinking fund", "basis": "flat", "rate": "500",
                                                 "effective_from": str(c.today - timedelta(days=400))})
    first = c.today.replace(day=1)
    starts = []
    for k in range(months - 1, -1, -1):
        y, mo = first.year, first.month - k
        while mo <= 0:
            y, mo = y - 1, mo + 12
        starts.append(date(y, mo, 1))
    paid = 0
    for idx, start in enumerate(starts):
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        due = start + timedelta(days=10)
        cycle = c.call("POST", "/billing/cycles", m, {"project_id": c.project_id, "period_start": str(start),
                                                       "period_end": str(end), "due_date": str(due)})
        c.call("POST", f"/billing/cycles/{cycle['id']}/generate", m)
        current = start == first
        if current:
            continue
        last_full = idx == len(starts) - 2
        invoices = c.db.execute(select(Invoice).where(Invoice.billing_cycle_id == uuid.UUID(cycle["id"]))).scalars().all()
        for inv in invoices:
            if str(inv.unit_id) == str(c.units[0]["id"]) and last_full:
                continue  # the demo resident is overdue for last month
            if c.rng.random() > (0.72 if last_full else 0.93):
                continue
            paid_on = min(c.today, due - timedelta(days=c.rng.randint(-6, 9)))
            c.call("POST", "/billing/payments/offline", m, {
                "unit_id": str(inv.unit_id), "amount": str(inv.total), "paid_on": str(paid_on),
                "method": c.rng.choice(["bank_transfer", "upi", "cheque"]), "reference": f"DEMO{c.rng.randint(100000, 999999)}"})
            paid += 1
    c.log.append(f"Billing: {months} monthly cycles, {paid} payments recorded")


def _property_ops(c: Ctx) -> None:
    from app.modules.property.models import ServiceRequest

    m, a = c.users["manager"], c.users["admin"]
    lift_vendor = c.call("POST", "/vendors", a, {"name": "Upward Lifts Pvt Ltd", "services": ["lift"], "email": "lifts@example.com"})
    c.call("POST", "/amc-contracts", m, {"project_id": c.project_id, "vendor_id": lift_vendor["id"],
                                         "title": "Lift comprehensive AMC", "start_date": str(c.today - timedelta(days=345)),
                                         "end_date": str(c.today + timedelta(days=20)), "contract_value": "540000",
                                         "renewal_reminder_days": 30})
    team = c.call("GET", f"/projects/{c.project_id}/work-order-assignees", m)[0]  # in-house team, created at setup
    team["id"] = team["vendor_id"]
    # Named members of the in-house team, added by the manager (Team & vendors page); they have no login.
    staff = [c.call("POST", "/vendors", m, {"name": name, "phone": phone, "services": skills, "is_individual": True})
             for name, phone, skills in [("Ramesh Patil", "+910000000311", ["plumbing", "carpentry", "civil"]),
                                         ("Anil Kadam", "+910000000312", ["electrical", "hvac", "intercom"])]]
    assets = []
    for code, tower_id in c.towers.items():
        for n in (1, 2):
            assets.append(c.call("POST", "/assets", m, {"project_id": c.project_id, "tower_id": tower_id, "category_code": "lift",
                                                       "code": f"LIFT-{code}{n}", "name": f"Tower {code} Lift {n}",
                                                       "criticality": "critical", "make": "Upward"}))
    for cat, code, name in [("dg", "DG-1", "Diesel generator 500 kVA"), ("pump", "PUMP-1", "Domestic water pump"),
                            ("stp", "STP-1", "Sewage treatment plant"), ("fire", "FIRE-1", "Fire alarm panel")]:
        assets.append(c.call("POST", "/assets", m, {"project_id": c.project_id, "category_code": cat, "code": code,
                                                   "name": name, "criticality": "high"}))
    for asset in assets:
        lift = asset["code"].startswith("LIFT")
        c.call("POST", "/pm-schedules", m, {"asset_id": asset["id"], "title": f"{'Monthly' if lift else 'Weekly'} service: {asset['name']}",
                                            "frequency": "monthly" if lift else "weekly",
                                            "next_due_date": str(c.today + timedelta(days=c.rng.randint(-3, 12))),
                                            "checklist": ["Visual inspection", "Safety checks", "Log readings"],
                                            "default_vendor_id": lift_vendor["id"] if lift else team["id"]})

    # Field staff and vendors have no login in this edition: the manager gives each job to the in-house team or a
    # vendor firm and records the progress.
    vendors = {cat: c.call("POST", "/vendors", m, {"name": name, "services": [cat], "phone": phone})
               for cat, name, phone in [("plumbing", "Shree Sai Plumbing Works", "+910000000301"),
                                        ("hvac", "CoolBreeze AC Services", "+910000000302"),
                                        ("electrical", "BrightSpark Electricals", "+910000000303")]}

    occupied = list(c.occupant.items())
    picks = c.rng.sample(occupied, k=min(len(occupied), 46))
    picks.insert(0, (str(c.units[0]["id"]), c.users["resident"]))
    created: list[tuple[dict, Any]] = []
    for unit_id, person in picks:
        cat, title, desc = c.rng.choice(REQUESTS)
        created.append((c.call("POST", "/service-requests", person, {"unit_id": unit_id, "category_code": cat,
                                                                      "title": title, "description": desc}), person))
    backdate: dict[str, int] = {}
    for i, (sr, person) in enumerate(created):
        fate = "open" if i == 0 else c.rng.choices(["open", "ack", "assigned", "resolved", "closed"], [2, 2, 3, 2, 4])[0]
        if i == 1:
            fate = "closed"
        if fate == "open":
            if c.rng.random() < 0.4:
                backdate[sr["id"]] = c.rng.randint(3, 6)  # old enough to breach its SLA
            continue
        c.call("POST", f"/service-requests/{sr['id']}/transition", m, {"action": "acknowledge"})
        if fate in ("assigned", "resolved", "closed"):
            vendor = vendors.get(sr["category_code"]) if c.rng.random() < 0.5 else None
            doer = next((p for p in staff if sr["category_code"] in p["services"]), team)
            wo = c.call("POST", "/work-orders", m, {"service_request_id": sr["id"], "title": f"Attend: {sr['title']}",
                                                    "vendor_id": (vendor or doer)["id"], "estimated_cost": "0"})
            if fate == "assigned" and c.rng.random() < 0.6:
                c.call("PATCH", f"/work-orders/{wo['id']}", m, {"scheduled_start": _visit(c, c.rng.randint(1, 3))})
        if fate in ("resolved", "closed"):
            c.call("POST", f"/service-requests/{sr['id']}/transition", m, {"action": "resolve", "note": "Fixed on site."})
            backdate[sr["id"]] = c.rng.randint(1, 26)
        if fate == "closed":
            c.call("POST", f"/service-requests/{sr['id']}/confirm-resolution", person,
                   {"rating": c.rng.choices([5, 4, 3, 2], [5, 4, 2, 1])[0], "comment": "Thanks"})
        elif fate == "ack" and c.rng.random() < 0.5:
            backdate[sr["id"]] = c.rng.randint(2, 5)
    _vendor_showcase(c, vendors)
    # synthetic history: spread requests over the last weeks (timestamps only; statuses came from the real API)
    for sr_id, days in backdate.items():
        sr = c.db.get(ServiceRequest, uuid.UUID(sr_id))
        shift = timedelta(days=days, hours=c.rng.randint(0, 20))
        for col in ("created_at", "response_due_at", "resolution_due_at", "responded_at", "closed_at"):
            if getattr(sr, col) is not None:
                setattr(sr, col, getattr(sr, col) - shift)
        if sr.resolved_at is not None:
            sr.resolved_at = sr.created_at + timedelta(hours=c.rng.randint(3, 60))
            sr.resolution_breached = sr.resolved_at > sr.resolution_due_at
    c.db.flush()
    c.log.append(f"Property: {len(assets)} assets with PM schedules, {len(created)} service requests")


def _visit(c: Ctx, days: int, hour: int = 11) -> str:
    from zoneinfo import ZoneInfo

    local = datetime.combine(c.today + timedelta(days=days), time(hour, 0), tzinfo=ZoneInfo("Asia/Kolkata"))
    return local.isoformat()


def _vendor_showcase(c: Ctx, vendors: dict[str, dict]) -> None:
    """Requests that show the resident progress view: a booked vendor visit and a vendor job under way."""
    m = c.users["manager"]
    for who, unit_id, cat, title, desc, started in [
        ("resident", str(c.units[0]["id"]), "hvac", "AC not cooling", "Split AC in the living room blows warm air.", False),
        ("tenant", next(u for u, p in c.occupant.items() if p is c.users["tenant"]), "plumbing",
         "Bathroom tap leaking", "The wash basin tap keeps dripping.", True),
    ]:
        sr = c.call("POST", "/service-requests", c.users[who], {"unit_id": unit_id, "category_code": cat,
                                                               "title": title, "description": desc})
        c.call("POST", f"/service-requests/{sr['id']}/transition", m, {"action": "acknowledge"})
        wo = c.call("POST", "/work-orders", m, {"service_request_id": sr["id"], "title": f"Attend: {title}",
                                                "vendor_id": vendors[cat]["id"], "estimated_cost": "0"})
        c.call("PATCH", f"/work-orders/{wo['id']}", m, {"scheduled_start": _visit(c, 0 if started else 1)})
        if started:
            c.call("POST", f"/work-orders/{wo['id']}/start", m, {})


def _slot(c: Ctx, amenity_id: str, day: date) -> dict | None:
    av = c.call("GET", f"/amenities/{amenity_id}/availability", c.users["manager"], params={"date": str(day)})
    free = [s for s in av["slots"] if s["available"]]
    return c.rng.choice(free[: max(1, len(free) // 2)] or free) if free else None


def _community(c: Ctx) -> None:
    m, g = c.users["manager"], c.users["gate"]
    pid = c.project_id
    amenities = [
        c.call("POST", "/amenities", m, {"project_id": pid, "name": "Clubhouse party hall", "amenity_type": "party_hall",
                                          "booking_mode": "exclusive", "slot_minutes": 120, "open_time": "10:00",
                                          "close_time": "22:00", "fee": "1500", "deposit": "0", "cancellation_hours": 24}),
        c.call("POST", "/amenities", m, {"project_id": pid, "name": "Tennis court", "amenity_type": "sports_court",
                                          "booking_mode": "exclusive", "slot_minutes": 60, "open_time": "06:00",
                                          "close_time": "21:00", "fee": "200", "max_bookings_per_unit": 3, "limit_period": "week"}),
        c.call("POST", "/amenities", m, {"project_id": pid, "name": "Swimming pool", "amenity_type": "pool",
                                          "booking_mode": "shared", "capacity": 20, "slot_minutes": 60,
                                          "open_time": "06:00", "close_time": "21:00", "fee": "0"}),
        c.call("POST", "/amenities", m, {"project_id": pid, "name": "Gym", "amenity_type": "gym", "booking_mode": "shared",
                                          "capacity": 15, "slot_minutes": 60, "open_time": "05:00", "close_time": "23:00", "fee": "0"}),
    ]
    bookers = c.rng.sample(list(c.occupant.items()), k=min(10, len(c.occupant)))
    bookers.insert(0, (str(c.units[0]["id"]), c.users["resident"]))
    booked = 0
    for unit_id, person in bookers:
        amenity = c.rng.choice(amenities)
        s = _slot(c, amenity["id"], c.today + timedelta(days=c.rng.randint(1, 5)))
        if s:
            c.call("POST", "/amenity-bookings", person, {"amenity_id": amenity["id"], "unit_id": unit_id,
                                                         "starts_at": s["starts_at"], "ends_at": s["ends_at"],
                                                         "expected_fee": amenity["fee"]})  # one slot
            booked += 1
    for title, body, cat, urgent, pinned in [
        ("Water supply interruption on Saturday", "Overhead tank cleaning: no water supply 10:00–14:00 on Saturday.", "maintenance", True, True),
        ("Winter carnival registrations open", "Stalls, games and music on the central lawn. RSVP in the app.", "event", False, False),
        ("Lift B2 annual inspection", "Tower B Lift 2 will be out of service on Tuesday morning for statutory inspection.", "maintenance", False, False),
    ]:
        c.call("POST", "/notices", m, {"project_id": pid, "title": title, "body": body, "category": cat, "is_urgent": urgent,
                                       "is_pinned": pinned, "audience": {"scope": "all", "tower_ids": []}})
    c.call("POST", "/polls", m, {"project_id": pid, "title": "Should the gym open at 5 am on weekdays?",
                                 "options": ["Yes, from 5 am", "No, keep 6 am"],
                                 "closes_at": (utcnow() + timedelta(days=6)).isoformat()})
    poll = c.call("GET", "/polls", m, params={"project_id": pid})[0]
    voters = [(u, p) for u, p in c.occupant.items() if p.id != c.users["resident"].id]
    for unit_id, person in c.rng.sample(voters, k=min(35, len(voters))):
        c.call("POST", f"/polls/{poll['poll_id']}/vote", person,
               {"option_ids": [c.rng.choice(poll["options"])["id"]], "unit_id": unit_id})
    start = datetime.combine(c.today + timedelta(days=9), datetime.min.time()) + timedelta(hours=11, minutes=30)  # 17:00 IST
    carnival = c.call("POST", "/events", m, {"project_id": pid, "title": "Winter carnival", "venue": "Central lawn",
                                             "starts_at": start.isoformat() + "Z", "ends_at": (start + timedelta(hours=4)).isoformat() + "Z"})
    c.call("POST", "/events", m, {"project_id": pid, "title": "Weekend yoga workshop", "venue": "Clubhouse",
                                  "starts_at": (start - timedelta(days=4, hours=10)).isoformat() + "Z",
                                  "ends_at": (start - timedelta(days=4, hours=8)).isoformat() + "Z", "fee": "300", "capacity": 25})
    for unit_id, person in c.rng.sample(list(c.occupant.items()), k=min(20, len(c.occupant))):
        if person.id != c.users["resident"].id:
            c.call("POST", f"/events/{carnival['id']}/rsvp", person, {"unit_id": unit_id, "response": "yes",
                                                                      "attendees": c.rng.randint(1, 4)})
    for itype, desc, loc in [("parking", "Car parked in my allotted slot B-12 again.", "Basement 1"),
                             ("noise", "Loud music from the floor above after midnight.", "Tower A"),
                             ("cleanliness", "Garbage left near the Tower C service lift.", "Tower C"),
                             ("pet", "Dog off leash in the children's play area.", "Play area")]:
        unit_id, person = c.rng.choice(list(c.occupant.items()))
        inc = c.call("POST", "/incidents", person, {"project_id": pid, "unit_id": unit_id, "incident_type": itype,
                                                    "description": desc, "location": loc})
        if itype in ("parking", "cleanliness"):
            c.call("POST", f"/incidents/{inc['id']}/transition", m, {"action": "acknowledge"})
        if itype == "cleanliness":
            c.call("POST", f"/incidents/{inc['id']}/transition", m, {"action": "resolve", "resolution": "Area cleaned."})
    res_unit = str(c.units[0]["id"])
    c.call("POST", "/visitor-passes", c.users["resident"], {
        "unit_id": res_unit, "guest_name": "Kiran Guest", "guest_count": 2, "valid_from": utcnow().isoformat(),
        "valid_until": (utcnow() + timedelta(hours=10)).isoformat()})
    for unit_id, _ in c.rng.sample(list(c.occupant.items()), k=min(8, len(c.occupant))):
        e = c.call("POST", "/gate/entries", g, {"project_id": pid, "unit_id": unit_id, "entry_type": "delivery",
                                                "visitor_name": c.rng.choice(["Courier", "Food delivery", "Grocery delivery"]),
                                                "company_name": c.rng.choice(["QuickShip", "FoodNow", "DailyKart"]),
                                                "leave_at_gate": True})
        c.call("POST", f"/gate/entries/{e['id']}/collected", g)
    c.call("POST", "/gate/entries", g, {"project_id": pid, "unit_id": res_unit, "entry_type": "walk_in",
                                        "visitor_name": "Arun (plumber)", "purpose": "Kitchen sink repair"})
    c.log.append(f"Community: {len(amenities)} amenities, {booked} bookings, 3 notices, 1 poll, 2 events, 4 incidents")


def _total(item: dict, qty: str) -> str:
    """The price the user is shown (and must confirm): line rounded, then tax on the line."""
    line = money(Decimal(item["price"]) * Decimal(qty))
    return str(line + tax_of(line, Decimal(item["tax_rate"])))


def _services(c: Ctx) -> None:
    m = c.users["manager"]
    pid = c.project_id
    every_day = {str(d): [{"start": "06:00", "end": "08:00", "capacity": 80}, {"start": "18:00", "end": "20:00", "capacity": 60}]
                 for d in range(7)}
    visits = {str(d): [{"start": "10:00", "end": "13:00", "capacity": 4}, {"start": "14:00", "end": "17:00", "capacity": 4}]
              for d in range(7)}
    catalog: dict[str, dict] = {}
    for name, cats, tmpl, items in [
        ("Fresh Dairy Co", ["daily_essentials"], every_day, [
            ("daily_essentials", "Toned milk", "litre", "56", "0", False, True, 0),
            ("daily_essentials", "Curd", "500 g", "45", "0", False, True, 0),
            ("daily_essentials", "Bread (whole wheat)", "loaf", "50", "0", False, True, 0)]),
        ("City Laundry", ["laundry"], visits, [("laundry", "Wash and iron", "kg", "90", "18", True, False, 4)]),
        ("Shine Car Wash", ["car_wash"], visits, [("car_wash", "Exterior car wash", "car", "350", "18", True, True, 4)]),
        ("Sparkle Home Services", ["home_cleaning"], visits, [("home_cleaning", "Deep cleaning (2 BHK)", "visit", "2999", "18", True, False, 12)]),
    ]:
        prov = c.call("POST", "/services/providers", m, {"name": name, "cutoff_time": "21:00", "slot_templates": tmpl})
        for cat in cats:
            c.call("POST", f"/services/providers/{prov['id']}/assignments", m, {"project_id": pid, "category_code": cat})
        for cat, item, uom, price, tax, visit, sub, lead in items:
            catalog[item] = c.call("POST", "/services/catalog", m, {
                "category_code": cat, "provider_id": prov["id"], "name": item, "unit_of_measure": uom, "price": price,
                "tax_rate": tax, "is_visit": visit, "subscribable": sub, "lead_time_hours": lead})
    start = str(c.today + timedelta(days=1))
    subs = 0
    subscribers = c.rng.sample(list(c.occupant.items()), k=min(40, len(c.occupant)))
    subscribers.insert(0, (str(c.units[0]["id"]), c.users["resident"]))
    for unit_id, person in subscribers:
        qty = str(c.rng.choice([1, 1, 2]))
        body = {"unit_id": unit_id, "catalog_item_id": catalog["Toned milk"]["id"], "quantity": qty, "frequency": "daily",
                "start_date": start, "expected_unit_total": _total(catalog["Toned milk"], qty)}
        r = c.call("POST", "/services/subscriptions", person, body, expect=(201, 422))
        if isinstance(r, dict) and "error" in r:
            # Seeding after the milkman's cut-off (21:00): tomorrow is closed, start on the first open day.
            start = str(r["error"].get("details", {}).get("earliest") or c.today + timedelta(days=2))
            c.call("POST", "/services/subscriptions", person, {**body, "start_date": start})
        subs += 1
    later = str(c.today + timedelta(days=2))
    orders = 0
    for unit_id, person in c.rng.sample(list(c.occupant.items()), k=min(12, len(c.occupant))) + [(str(c.units[0]["id"]), c.users["resident"])]:
        item = c.rng.choice(["Wash and iron", "Exterior car wash", "Deep cleaning (2 BHK)", "Curd"])
        qty = "2" if item == "Wash and iron" else "1"
        slots = [x for x in c.call("GET", "/services/slots", person, params={
            "project_id": pid, "provider_id": catalog[item]["provider_id"], "date": later,
            "catalog_item_id": catalog[item]["id"]}) if x["available"]]
        if not slots:
            continue
        c.call("POST", "/services/orders", person, {"unit_id": unit_id, "scheduled_date": later, "slot_id": slots[0]["id"],
                                                   "items": [{"catalog_item_id": catalog[item]["id"], "quantity": qty}],
                                                   "expected_total": _total(catalog[item], qty)})
        orders += 1
    c.log.append(f"Essential services: 4 providers, {len(catalog)} catalog items, {subs} subscriptions, {orders} orders")


def _household(c: Ctx) -> None:
    r = c.users["resident"]
    u = str(c.units[0]["id"])
    c.call("POST", "/domestic-staff", r, {"unit_id": u, "full_name": "Sunita (house help)", "staff_role": "maid",
                                          "working_days": [0, 1, 2, 3, 4, 5], "start_time": "08:00", "end_time": "11:00"})
    c.call("POST", "/domestic-staff", r, {"unit_id": u, "full_name": "Ramesh (driver)", "staff_role": "driver",
                                          "working_days": [0, 1, 2, 3, 4], "start_time": "09:00", "end_time": "19:00"})
    c.call("POST", "/vehicles", r, {"unit_id": u, "registration_number": "MH12DE0001", "make_model": "Compact SUV"})
    for title, kind, days, rec in [("Car insurance renewal", "insurance", 18, "yearly"), ("AC service", "service", 9, "quarterly"),
                                   ("Water purifier filter change", "service", 40, "quarterly")]:
        c.call("POST", "/household-reminders", r, {"unit_id": u, "title": title, "reminder_type": kind,
                                                   "due_date": str(c.today + timedelta(days=days)), "recurrence": rec})
    c.log.append("Household: demo resident has 2 domestic staff, a vehicle and 3 reminders")


def _concierge(c: Ctx) -> None:
    r, d = c.users["resident"], c.users["desk"]
    types = {t["code"]: t for t in c.call("GET", "/concierge/services", r, params={"project_id": c.project_id})}
    req = c.call("POST", "/concierge/requests", r, {
        "unit_id": str(c.units[0]["id"]), "request_type_id": types["travel_booking"]["id"],
        "details": {"from_city": "Pune", "to_city": "Goa", "travel_date": str(c.today + timedelta(days=21)), "travellers": "2",
                    "mode": "flight"}})
    c.call("POST", f"/concierge/requests/{req['id']}/acknowledge", d, {"note": None})
    c.call("POST", f"/concierge/requests/{req['id']}/quotes", d, {"amount": "11800", "scope_description": "2 return economy tickets, 1 checked bag each"})
    n = 1
    for unit_id, person in c.rng.sample(list(c.occupant.items()), k=min(6, len(c.occupant))):
        t = types["event_tickets"]
        cr = c.call("POST", "/concierge/requests", person, {"unit_id": unit_id, "request_type_id": t["id"],
                                                           "details": {"event": c.rng.choice(["Jazz night", "Cricket match", "Stand-up show"]),
                                                                       "tickets": str(c.rng.randint(2, 4))}})
        if c.rng.random() < 0.5:
            c.call("POST", f"/concierge/requests/{cr['id']}/acknowledge", d, {"note": None})
        n += 1
    c.log.append(f"Concierge: {n} requests (one quoted to the demo resident)")


def _jobs(c: Ctx) -> None:
    from app.workers.jobs import run_job

    for name in ("property.sla", "property.pm", "property.amc", "services.subscriptions", "billing.late_fees",
                 "community.event_reminders", "household.reminders"):
        with c.db.begin_nested():
            run_job(name, db=c.db)


# ======================================================================================================== entry

def _client_for(db: Session) -> TestClient:
    from app.main import app

    def _override() -> Iterator[Session]:
        sp = db.begin_nested()
        try:
            yield db
            if sp.is_active:
                sp.commit()
        except Exception:
            if sp.is_active:
                sp.rollback()
            raise

    app.dependency_overrides[get_db] = _override
    return TestClient(app, raise_server_exceptions=True)


def seed(db: Session, *, password: str = DEFAULT_PASSWORD, floors: int = 20, per_floor: int = 4, months: int = 6,
         rng_seed: int = 7) -> list[str]:
    """Populate an empty database. The caller owns the transaction (commit or roll back)."""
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
        c = Ctx(db=db, client=client, rng=random.Random(rng_seed), today=local_today("Asia/Kolkata"), password=password)
        _setup(c)
        _property(c, floors, per_floor)
        _staff(c)
        _occupancy(c)
        _billing(c, months)
        _property_ops(c)
        _community(c)
        _services(c)
        _household(c)
        _concierge(c)
        _jobs(c)
        return c.log
    finally:
        settings.rate_limit_enabled = limits
        if previous is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = previous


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
    print("Demo Residency seeded (synthetic data):")
    for line in log:
        print(f"  - {line}")
    print("\nLogins (password: the DEMO_PASSWORD you set, default shown in README):")
    for role, email in [("Owner", "owner@example.com"), ("Manager", "manager@example.com"), ("Resident", "resident@example.com"),
                        ("Tenant", "tenant@example.com"), ("Gate", "gate@example.com"),
                        ("Concierge desk", "desk@example.com"), ("Super admin", "admin@example.com")]:
        print(f"  {role:15} {email}")
    if not get_settings().demo_mode:
        print("\nSet DEMO_MODE=true so the app shows the DEMO DATA badge.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
