"""Household management: domestic staff (with recurring gate passes and attendance), vehicles, pets, appliances,
reminders, the document vault, a monthly summary and a household calendar.

Access model (unit-scoped resident grants):
* `view_household` / `manage_household` — vehicles, pets, appliances, reminders, summary, calendar;
* `view_household_private` / `manage_domestic_staff` — domestic staff;
* `view_household_private` / `manage_documents` — documents. A document is either shared with the current household
  (`visibility="household"`) or kept to the unit's owners (`visibility="owners"`), so a non-resident owner and an
  occupying tenant never see each other's private files.
Building staff do not see household data, except that gate staff can look up which unit a vehicle belongs to.
"""

from __future__ import annotations

import calendar as cal
import re
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Conflict, Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.utils import local_today, money, tz
from app.modules.community import gate_service
from app.modules.community.models import AmenityBooking, Event, EventRsvp, GateEntry, VisitorPass
from app.modules.household.models import (
    DomesticStaff,
    DomesticStaffUnitLink,
    HomeAppliance,
    HouseholdDocument,
    HouseholdReminder,
    Pet,
    Vehicle,
)
from app.modules.household.schemas import (
    ApplianceIn,
    ApplianceUpdate,
    DomesticStaffIn,
    DomesticStaffLinkOut,
    DomesticStaffLinkUpdate,
    PetIn,
    PetUpdate,
    ReminderIn,
    VehicleIn,
    VehicleUpdate,
    no_id_numbers,
)
from app.modules.notifications.service import notify
from app.modules.platform_core.models import Attachment, Household, ParkingSlot, Unit
from app.modules.platform_core.occupancy_service import active_household
from app.modules.platform_core.recipients import unit_residents
from app.modules.platform_core.service import project_timezone
from app.modules.platform_core.system_service import signed_url_for, store_attachment

OWNER_ROLES = ("resident_owner", "non_resident_owner")


def _unit(db: Session, unit_id: uuid.UUID) -> Unit:
    u = db.get(Unit, unit_id)
    if u is None:
        raise NotFound()
    return u


def _require(ctx: AccessContext, unit: Unit, perm: str, view_perm: str = "view_household") -> None:
    """Unit-scoped resident permission. 404 when the user cannot see the unit's household at all."""
    if unit.id in ctx.unit_ids_for(perm):
        return
    if unit.id in ctx.unit_ids_for(view_perm) or unit.id in ctx.unit_ids:
        raise Forbidden()
    raise NotFound()


def _household(db: Session, unit: Unit) -> Household:
    hh = active_household(db, unit.id)
    if hh is None:
        raise Conflict("This unit has no active household")
    return hh


def _today(db: Session, project_id: uuid.UUID) -> date:
    return local_today(project_timezone(db, project_id))


def _get_owned(db: Session, ctx: AccessContext, model, obj_id: uuid.UUID, perm: str, view_perm: str):
    obj = db.get(model, obj_id)
    if obj is None or obj.unit_id not in ctx.unit_ids_for(view_perm):
        raise NotFound()
    if obj.unit_id not in ctx.unit_ids_for(perm):
        raise Forbidden()
    return obj


def _units_for(ctx: AccessContext, perm: str, unit_id: uuid.UUID | None) -> list[uuid.UUID]:
    units = ctx.unit_ids_for(perm)
    if unit_id:
        if unit_id not in units:
            raise NotFound()
        return [unit_id]
    return list(units)


# ===================================================================================================== domestic staff


def _link_out(db: Session, ctx: AccessContext, link: DomesticStaffUnitLink, reveal: bool = False) -> dict[str, Any]:
    st = link.staff
    others = db.execute(select(func.count()).select_from(DomesticStaffUnitLink).where(
        DomesticStaffUnitLink.staff_id == st.id, DomesticStaffUnitLink.id != link.id,
        DomesticStaffUnitLink.status == "active")).scalar_one()
    p = db.get(VisitorPass, link.visitor_pass_id) if link.visitor_pass_id else None
    return DomesticStaffLinkOut(
        link_id=link.id, staff_id=st.id, unit_id=link.unit_id, full_name=st.full_name, staff_role=st.staff_role,
        phone=st.phone, photo_attachment_id=st.photo_attachment_id, working_days=link.working_days,
        start_time=link.start_time, end_time=link.end_time, status=link.status,
        gate_code=p.code if reveal and p and p.status == "active" else None,
        gate_token=p.token if reveal and p and p.status == "active" else None,
        other_households=others).model_dump(mode="json")


def add_domestic_staff(db: Session, ctx: AccessContext, data: DomesticStaffIn) -> dict[str, Any]:
    unit = _unit(db, data.unit_id)
    _require(ctx, unit, "manage_domestic_staff", "view_household_private")
    hh = _household(db, unit)
    if data.photo_attachment_id:
        att = db.get(Attachment, data.photo_attachment_id)
        if att is None or att.uploaded_by != ctx.user_id:
            raise ValidationFailed("Upload the staff photo first")
    # The same person often works in several flats: match on phone within the project, but never expose
    # the other households to this one (only a count).
    staff = None
    if data.phone:
        staff = db.execute(select(DomesticStaff).where(DomesticStaff.project_id == unit.project_id,
                                                       DomesticStaff.phone == data.phone,
                                                       DomesticStaff.is_active.is_(True))).scalars().first()
    if staff is None:
        staff = DomesticStaff(project_id=unit.project_id, full_name=data.full_name.strip(), staff_role=data.staff_role,
                              phone=data.phone, photo_attachment_id=data.photo_attachment_id,
                              created_by=ctx.user_id)
        db.add(staff)
        db.flush()
    existing = db.execute(select(DomesticStaffUnitLink).where(DomesticStaffUnitLink.staff_id == staff.id,
                                                              DomesticStaffUnitLink.household_id == hh.id)
                          ).scalar_one_or_none()
    if existing and existing.status != "revoked":
        raise Conflict("This person is already registered with your household")
    link = existing or DomesticStaffUnitLink(staff_id=staff.id, unit_id=unit.id, household_id=hh.id,
                                             project_id=unit.project_id, created_by=ctx.user_id)
    link.working_days, link.start_time, link.end_time = data.working_days, data.start_time, data.end_time
    link.status = "active"
    if link not in db:
        db.add(link)
    db.flush()
    p = gate_service.issue_staff_pass(db, ctx, unit=unit, link_id=link.id, name=staff.full_name, phone=staff.phone)
    link.visitor_pass_id = p.id
    db.flush()
    db.refresh(link)
    audit(db, ctx, "domestic_staff.added", "domestic_staff_link", link.id, project_id=unit.project_id,
          changes={"name": staff.full_name, "role": staff.staff_role})
    return _link_out(db, ctx, link, reveal=True)


def list_domestic_staff(db: Session, ctx: AccessContext, unit_id: uuid.UUID | None) -> list[dict[str, Any]]:
    units = _units_for(ctx, "view_household_private", unit_id)
    hh_ids = [h.id for u in units if (h := active_household(db, u))]
    rows = db.execute(select(DomesticStaffUnitLink).where(DomesticStaffUnitLink.household_id.in_(hh_ids),
                                                          DomesticStaffUnitLink.status != "revoked")
                      .order_by(DomesticStaffUnitLink.created_at)).scalars().all()
    return [_link_out(db, ctx, link, reveal=link.unit_id in ctx.unit_ids_for("manage_domestic_staff"))
            for link in rows]


def _get_link(db: Session, ctx: AccessContext, link_id: uuid.UUID, perm: str = "manage_domestic_staff"
              ) -> DomesticStaffUnitLink:
    link = db.execute(select(DomesticStaffUnitLink).where(DomesticStaffUnitLink.id == link_id)
                      .with_for_update(of=DomesticStaffUnitLink)).scalar_one_or_none()
    if link is None or link.unit_id not in ctx.unit_ids_for("view_household_private"):
        raise NotFound()
    hh = active_household(db, link.unit_id)
    if hh is None or hh.id != link.household_id:  # a previous household's staff record
        raise NotFound()
    if link.unit_id not in ctx.unit_ids_for(perm):
        raise Forbidden()
    return link


def staff_link_action(db: Session, ctx: AccessContext, link_id: uuid.UUID, action: str) -> dict[str, Any]:
    link = _get_link(db, ctx, link_id)
    target = {"suspend": "suspended", "resume": "active", "revoke": "revoked"}[action]
    allowed = {"suspend": ("active",), "resume": ("suspended",), "revoke": ("active", "suspended")}[action]
    if link.status not in allowed:
        raise InvalidTransition(f"Staff access is {link.status}")
    link.status = target
    gate_service.set_pass_status(db, link.visitor_pass_id, {"suspended": "suspended", "active": "active",
                                                            "revoked": "revoked"}[target])
    audit(db, ctx, f"domestic_staff.{action}", "domestic_staff_link", link.id, project_id=link.project_id)
    return _link_out(db, ctx, link, reveal=target == "active")


def update_staff_link(db: Session, ctx: AccessContext, link_id: uuid.UUID, data: DomesticStaffLinkUpdate
                      ) -> dict[str, Any]:
    link = _get_link(db, ctx, link_id)
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(link, k, v)
    if link.start_time and link.end_time and link.end_time <= link.start_time:
        raise ValidationFailed("end_time must be after start_time")
    audit(db, ctx, "domestic_staff.updated", "domestic_staff_link", link.id, project_id=link.project_id)
    return _link_out(db, ctx, link, reveal=True)


def attendance(db: Session, ctx: AccessContext, link_id: uuid.UUID, month: str | None) -> dict[str, Any]:
    link = _get_link(db, ctx, link_id, perm="view_household_private")
    zone = tz(project_timezone(db, link.project_id))
    first, last = _month_bounds(month, _today(db, link.project_id))
    start = datetime.combine(first, datetime.min.time(), tzinfo=zone)
    end = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    entries = db.execute(select(GateEntry).where(
        GateEntry.unit_id == link.unit_id, GateEntry.entered_at >= start, GateEntry.entered_at < end,
        or_(GateEntry.visitor_pass_id == link.visitor_pass_id, GateEntry.domestic_staff_id == link.staff_id))
        .order_by(GateEntry.entered_at)).scalars().all()
    days: dict[date, dict[str, Any]] = {}
    for e in entries:
        d = e.entered_at.astimezone(zone).date()
        rec = days.setdefault(d, {"date": d.isoformat(), "first_in": e.entered_at.astimezone(zone).strftime("%H:%M"),
                                  "last_out": None, "entries": 0})
        rec["entries"] += 1
        if e.exited_at:
            rec["last_out"] = e.exited_at.astimezone(zone).strftime("%H:%M")
    today = _today(db, link.project_id)
    scheduled = [first + timedelta(days=k) for k in range((last - first).days + 1)
                 if (first + timedelta(days=k)).weekday() in link.working_days and first + timedelta(days=k) <= today
                 and first + timedelta(days=k) >= link.created_at.astimezone(zone).date()]
    absent = [d.isoformat() for d in scheduled if d not in days]
    return {"link_id": link.id, "month": first.strftime("%Y-%m"), "present_days": len(days),
            "scheduled_days": len(scheduled), "absent_days": absent,
            "days": [days[d] for d in sorted(days)]}


def _month_bounds(month: str | None, today: date) -> tuple[date, date]:
    if month:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ValidationFailed("month must be YYYY-MM")
        y, m = map(int, month.split("-"))
        if not 1 <= m <= 12:
            raise ValidationFailed("month must be YYYY-MM")
    else:
        y, m = today.year, today.month
    return date(y, m, 1), date(y, m, cal.monthrange(y, m)[1])


# ===================================================================================================== vehicles


def _norm_reg(reg: str) -> str:
    return re.sub(r"[\s-]", "", reg).upper()


def add_vehicle(db: Session, ctx: AccessContext, data: VehicleIn) -> Vehicle:
    unit = _unit(db, data.unit_id)
    _require(ctx, unit, "manage_household")
    hh = _household(db, unit)
    reg = _norm_reg(data.registration_number)
    if db.execute(select(Vehicle.id).where(Vehicle.project_id == unit.project_id, Vehicle.registration_number == reg,
                                           Vehicle.is_active.is_(True))).first():
        raise Conflict("This vehicle is already registered in the project; contact the management office")
    _check_parking(db, unit, data.parking_slot_id)
    v = Vehicle(project_id=unit.project_id, unit_id=unit.id, household_id=hh.id, vehicle_type=data.vehicle_type,
                registration_number=reg, make_model=data.make_model, color=data.color, tag_id=data.tag_id,
                parking_slot_id=data.parking_slot_id, created_by=ctx.user_id)
    db.add(v)
    db.flush()
    audit(db, ctx, "vehicle.added", "vehicle", v.id, project_id=unit.project_id, changes={"registration": reg})
    return v


def _check_parking(db: Session, unit: Unit, slot_id: uuid.UUID | None) -> None:
    if slot_id is None:
        return
    slot = db.get(ParkingSlot, slot_id)
    if slot is None or slot.project_id != unit.project_id or slot.unit_id != unit.id:
        raise ValidationFailed("That parking slot is not allotted to this unit")


def update_vehicle(db: Session, ctx: AccessContext, vehicle_id: uuid.UUID, data: VehicleUpdate) -> Vehicle:
    v = _get_owned(db, ctx, Vehicle, vehicle_id, "manage_household", "view_household")
    changes = data.model_dump(exclude_unset=True)
    if "parking_slot_id" in changes:
        _check_parking(db, db.get(Unit, v.unit_id), changes["parking_slot_id"])
    for k, val in changes.items():
        setattr(v, k, val)
    audit(db, ctx, "vehicle.updated", "vehicle", v.id, project_id=v.project_id)
    return v


def remove_vehicle(db: Session, ctx: AccessContext, vehicle_id: uuid.UUID) -> None:
    v = _get_owned(db, ctx, Vehicle, vehicle_id, "manage_household", "view_household")
    v.is_active = False
    audit(db, ctx, "vehicle.removed", "vehicle", v.id, project_id=v.project_id)


def lookup_vehicle(db: Session, ctx: AccessContext, project_id: uuid.UUID, registration: str) -> dict[str, Any]:
    """Gate/parking enforcement: which unit a registration belongs to (no resident identities)."""
    ctx.require("manage_gate", project_id=project_id)
    reg = _norm_reg(registration)
    row = db.execute(select(Vehicle, Unit.unit_number).join(Unit, Unit.id == Vehicle.unit_id).where(
        Vehicle.project_id == project_id, Vehicle.registration_number == reg, Vehicle.is_active.is_(True))).first()
    audit(db, ctx, "vehicle.lookup", "vehicle", row[0].id if row else None, project_id=project_id,
          changes={"registration": reg, "found": bool(row)})
    if row is None:
        return {"registered": False, "registration_number": reg}
    v, unit_number = row
    slot = db.get(ParkingSlot, v.parking_slot_id) if v.parking_slot_id else None
    return {"registered": True, "registration_number": reg, "unit_number": unit_number,
            "vehicle_type": v.vehicle_type, "make_model": v.make_model, "parking_slot": slot.code if slot else None}


# ===================================================================================================== pets


def add_pet(db: Session, ctx: AccessContext, data: PetIn) -> Pet:
    unit = _unit(db, data.unit_id)
    _require(ctx, unit, "manage_household")
    hh = _household(db, unit)
    p = Pet(project_id=unit.project_id, unit_id=unit.id, household_id=hh.id, pet_type=data.pet_type, name=data.name,
            breed=data.breed, vaccination_due_date=data.vaccination_due_date, created_by=ctx.user_id)
    db.add(p)
    db.flush()
    if data.vaccination_due_date:
        _upsert_auto_reminder(db, ctx, unit, hh, kind="pet_vaccination", ref=None, pet=p,
                              title=f"{p.name}: vaccination due", due=data.vaccination_due_date, notify_days=7)
    audit(db, ctx, "pet.added", "pet", p.id, project_id=unit.project_id)
    return p


def update_pet(db: Session, ctx: AccessContext, pet_id: uuid.UUID, data: PetUpdate) -> Pet:
    p = _get_owned(db, ctx, Pet, pet_id, "manage_household", "view_household")
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(p, k, v)
    if changes.get("vaccination_due_date"):
        unit = db.get(Unit, p.unit_id)
        _upsert_auto_reminder(db, ctx, unit, _household(db, unit), kind="pet_vaccination", ref=None, pet=p,
                              title=f"{p.name}: vaccination due", due=p.vaccination_due_date, notify_days=7)
    audit(db, ctx, "pet.updated", "pet", p.id, project_id=p.project_id)
    return p


# ===================================================================================================== appliances


def _next_service(a: HomeAppliance, today: date) -> date | None:
    if not a.service_interval_days:
        return None
    base = a.last_service_date or a.purchase_date or today
    return base + timedelta(days=a.service_interval_days)


def _upsert_auto_reminder(db: Session, ctx: AccessContext, unit: Unit, hh: Household, *, kind: str,
                          ref: HomeAppliance | None, title: str, due: date | None, notify_days: int,
                          pet: Pet | None = None) -> None:
    """One active auto-reminder per (appliance|pet, kind); updated in place when dates change."""
    stmt = select(HouseholdReminder).where(HouseholdReminder.unit_id == unit.id,
                                           HouseholdReminder.reminder_type == kind,
                                           HouseholdReminder.status == "active")
    if ref is not None:
        stmt = stmt.where(HouseholdReminder.appliance_id == ref.id)
    else:
        stmt = stmt.where(HouseholdReminder.notes == f"pet:{pet.id}")
    r = db.execute(stmt).scalars().first()
    if due is None:
        if r:
            r.status = "dismissed"
        return
    if r is None:
        r = HouseholdReminder(project_id=unit.project_id, unit_id=unit.id, household_id=hh.id, reminder_type=kind,
                              appliance_id=ref.id if ref else None, notes=None if ref else f"pet:{pet.id}",
                              created_by=ctx.user_id)
        db.add(r)
    r.title, r.due_date, r.notify_days_before, r.last_notified_on = title[:200], due, notify_days, None
    db.flush()


def _sync_appliance_reminders(db: Session, ctx: AccessContext, a: HomeAppliance) -> None:
    unit = db.get(Unit, a.unit_id)
    hh = _household(db, unit)
    label = " ".join(x for x in (a.brand, a.appliance_type.replace("_", " ")) if x)
    _upsert_auto_reminder(db, ctx, unit, hh, kind="appliance_service", ref=a, title=f"Service due: {label}",
                          due=a.next_service_date if a.is_active else None, notify_days=3)
    _upsert_auto_reminder(db, ctx, unit, hh, kind="warranty_expiry", ref=a, title=f"Warranty ending: {label}",
                          due=a.warranty_end if a.is_active and a.warranty_end and a.warranty_end >= _today(
                              db, a.project_id) else None, notify_days=30)


def add_appliance(db: Session, ctx: AccessContext, data: ApplianceIn) -> HomeAppliance:
    unit = _unit(db, data.unit_id)
    _require(ctx, unit, "manage_household")
    hh = _household(db, unit)
    a = HomeAppliance(project_id=unit.project_id, household_id=hh.id, created_by=ctx.user_id,
                      **data.model_dump())
    a.next_service_date = _next_service(a, _today(db, unit.project_id))
    db.add(a)
    db.flush()
    _sync_appliance_reminders(db, ctx, a)
    audit(db, ctx, "appliance.added", "home_appliance", a.id, project_id=unit.project_id,
          changes={"type": a.appliance_type})
    return a


def update_appliance(db: Session, ctx: AccessContext, appliance_id: uuid.UUID, data: ApplianceUpdate
                     ) -> HomeAppliance:
    a = _get_owned(db, ctx, HomeAppliance, appliance_id, "manage_household", "view_household")
    for k, v in data.model_dump(exclude_unset=True).items():
        setattr(a, k, v)
    a.next_service_date = _next_service(a, _today(db, a.project_id))
    _sync_appliance_reminders(db, ctx, a)
    audit(db, ctx, "appliance.updated", "home_appliance", a.id, project_id=a.project_id)
    return a


def appliance_serviced(db: Session, ctx: AccessContext, appliance_id: uuid.UUID, service_date: date
                       ) -> HomeAppliance:
    a = _get_owned(db, ctx, HomeAppliance, appliance_id, "manage_household", "view_household")
    if service_date > _today(db, a.project_id):
        raise ValidationFailed("The service date cannot be in the future")
    a.last_service_date = service_date
    a.next_service_date = _next_service(a, _today(db, a.project_id))
    _sync_appliance_reminders(db, ctx, a)
    audit(db, ctx, "appliance.serviced", "home_appliance", a.id, project_id=a.project_id,
          changes={"date": service_date})
    return a


def appliance_out(db: Session, a: HomeAppliance) -> dict[str, Any]:
    from app.modules.household.schemas import ApplianceOut

    o = ApplianceOut.model_validate(a)
    o.warranty_active = a.warranty_end >= _today(db, a.project_id) if a.warranty_end else None
    return o.model_dump(mode="json")


# ===================================================================================================== reminders


def add_reminder(db: Session, ctx: AccessContext, data: ReminderIn) -> HouseholdReminder:
    unit = _unit(db, data.unit_id)
    _require(ctx, unit, "manage_household")
    hh = _household(db, unit)
    r = HouseholdReminder(project_id=unit.project_id, unit_id=unit.id, household_id=hh.id, created_by=ctx.user_id,
                          **data.model_dump(exclude={"unit_id"}))
    db.add(r)
    db.flush()
    audit(db, ctx, "reminder.added", "household_reminder", r.id, project_id=unit.project_id)
    return r


def _advance(r: HouseholdReminder) -> date | None:
    d = r.due_date
    months = {"monthly": 1, "quarterly": 3, "yearly": 12}.get(r.recurrence)
    if months:
        m = d.month - 1 + months
        y, m = d.year + m // 12, m % 12 + 1
        return date(y, m, min(d.day, cal.monthrange(y, m)[1]))
    if r.recurrence == "custom" and r.interval_days:
        return d + timedelta(days=r.interval_days)
    return None


def reminder_action(db: Session, ctx: AccessContext, reminder_id: uuid.UUID, action: str) -> HouseholdReminder:
    r = _get_owned(db, ctx, HouseholdReminder, reminder_id, "manage_household", "view_household")
    if r.status != "active":
        raise InvalidTransition(f"Reminder is {r.status}")
    if action == "done":
        if r.reminder_type == "appliance_service" and r.appliance_id:
            # marking the service done records it as serviced today and rolls the reminder forward
            appliance_serviced(db, ctx, r.appliance_id, _today(db, r.project_id))
            db.refresh(r)
        else:
            nxt = _advance(r)
            if nxt:
                r.due_date, r.last_notified_on = nxt, None
            else:
                r.status = "done"
    else:
        r.status = "dismissed"
    audit(db, ctx, f"reminder.{action}", "household_reminder", r.id, project_id=r.project_id)
    return r


def send_due_reminders(db: Session) -> int:
    """Notify the household once per due date, `notify_days_before` ahead (and once if already overdue)."""
    sent = 0
    rows = db.execute(select(HouseholdReminder).where(HouseholdReminder.status == "active")
                      .with_for_update(skip_locked=True)).scalars().all()
    for r in rows:
        today = _today(db, r.project_id)
        window_start = r.due_date - timedelta(days=r.notify_days_before)
        if today < window_start or (r.last_notified_on and r.last_notified_on >= window_start):
            continue
        hh = active_household(db, r.unit_id)
        if hh is None or hh.id != r.household_id:
            continue  # the household moved out
        overdue = today > r.due_date
        notify(db, unit_residents(db, r.unit_id, "view_household"),
               title=("Overdue: " if overdue else "Reminder: ") + r.title,
               body=f"Due {r.due_date.isoformat()}", category="household", project_id=r.project_id,
               link="/household/reminders", entity_type="household_reminder", entity_id=r.id)
        r.last_notified_on = today
        sent += 1
    return sent


# ===================================================================================================== documents


def _owner_units(ctx: AccessContext) -> set[uuid.UUID]:
    return {g.scope_id for g in ctx.grants if g.scope_type == "unit" and g.role_key in OWNER_ROLES}


def _doc_visible(db: Session, ctx: AccessContext, d: HouseholdDocument) -> bool:
    if d.is_deleted:
        return False
    if d.uploaded_by == ctx.user_id:
        return True
    if d.household_id is None:  # owners-only document
        return d.unit_id in _owner_units(ctx) and d.unit_id in ctx.unit_ids_for("manage_documents") | \
            ctx.unit_ids_for("view_household_private")
    hh = active_household(db, d.unit_id)
    return hh is not None and hh.id == d.household_id and d.unit_id in ctx.unit_ids_for("view_household_private")


def upload_document(db: Session, ctx: AccessContext, *, unit_id: uuid.UUID, title: str, doc_type: str,
                    visibility: str, expires_on: date | None, data: bytes, filename: str, content_type: str
                    ) -> HouseholdDocument:
    unit = _unit(db, unit_id)
    _require(ctx, unit, "manage_documents", "view_household_private")
    try:
        no_id_numbers(title)
    except ValueError as e:
        raise ValidationFailed(str(e)) from e
    if visibility not in ("household", "owners"):
        raise ValidationFailed("visibility must be household or owners")
    hh = active_household(db, unit.id)
    if visibility == "owners":
        if unit.id not in _owner_units(ctx):
            raise Forbidden("Only owners can keep owner-only documents")
        household_id = None
    else:
        if hh is None or unit.id not in ctx.unit_ids_for("view_household_private"):
            raise Forbidden("You are not part of the current household; use owner-only visibility")
        household_id = hh.id
    att = store_attachment(db, ctx, data=data, filename=filename, content_type=content_type,
                           purpose="household_document", unit_id=unit.id, project_id=unit.project_id,
                           owner_type="household_document")
    d = HouseholdDocument(project_id=unit.project_id, unit_id=unit.id, household_id=household_id, title=title.strip(),
                          doc_type=doc_type, attachment_id=att.id, expires_on=expires_on, uploaded_by=ctx.user_id)
    db.add(d)
    db.flush()
    att.owner_id = d.id
    if expires_on and hh is not None and household_id is not None:
        _upsert_doc_expiry(db, ctx, unit, hh, d)
    audit(db, ctx, "document.uploaded", "household_document", d.id, project_id=unit.project_id,
          changes={"title": d.title, "type": doc_type, "visibility": visibility})
    return d


def _upsert_doc_expiry(db: Session, ctx: AccessContext, unit: Unit, hh: Household, d: HouseholdDocument) -> None:
    db.add(HouseholdReminder(project_id=unit.project_id, unit_id=unit.id, household_id=hh.id,
                             title=f"Document expiring: {d.title}"[:200], reminder_type="document_expiry",
                             due_date=d.expires_on, notify_days_before=30, created_by=ctx.user_id))


def list_documents(db: Session, ctx: AccessContext, unit_id: uuid.UUID | None) -> list[dict[str, Any]]:
    units = set(ctx.unit_ids_for("view_household_private")) | set(ctx.unit_ids_for("manage_documents"))
    if unit_id:
        if unit_id not in units:
            raise NotFound()
        units = {unit_id}
    rows = db.execute(select(HouseholdDocument, Attachment).join(Attachment, Attachment.id ==
                                                                 HouseholdDocument.attachment_id)
                      .where(HouseholdDocument.unit_id.in_(list(units)), HouseholdDocument.is_deleted.is_(False))
                      .order_by(HouseholdDocument.created_at.desc())).all()
    return [document_out(d, att) for d, att in rows if _doc_visible(db, ctx, d)]


def document_out(d: HouseholdDocument, att: Attachment) -> dict[str, Any]:
    return {"id": d.id, "unit_id": d.unit_id, "title": d.title, "doc_type": d.doc_type,
            "visibility": "owners" if d.household_id is None else "household", "expires_on": d.expires_on,
            "filename": att.filename, "size_bytes": att.size_bytes, "uploaded_by": d.uploaded_by,
            "created_at": d.created_at}


def _get_document(db: Session, ctx: AccessContext, doc_id: uuid.UUID) -> HouseholdDocument:
    d = db.get(HouseholdDocument, doc_id)
    if d is None or not _doc_visible(db, ctx, d):
        raise NotFound()
    return d


def document_download(db: Session, ctx: AccessContext, doc_id: uuid.UUID) -> dict[str, Any]:
    d = _get_document(db, ctx, doc_id)
    att = db.get(Attachment, d.attachment_id)
    audit(db, ctx, "document.downloaded", "household_document", d.id, project_id=d.project_id)
    return signed_url_for(att)


def delete_document(db: Session, ctx: AccessContext, doc_id: uuid.UUID) -> None:
    d = _get_document(db, ctx, doc_id)
    if d.uploaded_by != ctx.user_id and d.unit_id not in ctx.unit_ids_for("manage_documents"):
        raise Forbidden()
    d.is_deleted = True
    audit(db, ctx, "document.deleted", "household_document", d.id, project_id=d.project_id)


# ===================================================================================================== overview


def my_households(db: Session, ctx: AccessContext) -> list[dict[str, Any]]:
    out = []
    for uid in sorted(ctx.unit_ids_for("view_household"), key=str):
        unit = db.get(Unit, uid)
        hh = active_household(db, uid)
        counts = {}
        if hh:
            for name, model in (("vehicles", Vehicle), ("pets", Pet), ("appliances", HomeAppliance)):
                counts[name] = db.execute(select(func.count()).select_from(model).where(
                    model.household_id == hh.id, model.is_active.is_(True))).scalar_one()
            counts["active_reminders"] = db.execute(select(func.count()).select_from(HouseholdReminder).where(
                HouseholdReminder.household_id == hh.id, HouseholdReminder.status == "active")).scalar_one()
            if uid in ctx.unit_ids_for("view_household_private"):
                counts["domestic_staff"] = db.execute(select(func.count()).select_from(DomesticStaffUnitLink).where(
                    DomesticStaffUnitLink.household_id == hh.id, DomesticStaffUnitLink.status == "active")
                ).scalar_one()
        out.append({"unit_id": uid, "unit_number": unit.unit_number, "project_id": unit.project_id,
                    "household_id": hh.id if hh else None, "household_name": hh.name if hh else None,
                    "counts": counts})
    return out


def monthly_summary(db: Session, ctx: AccessContext, unit_id: uuid.UUID, month: str | None) -> dict[str, Any]:
    from app.modules.billing import service as billing
    from app.modules.essential_services.models import ServiceOrder

    unit = _unit(db, unit_id)
    _require(ctx, unit, "view_household")
    zone = tz(project_timezone(db, unit.project_id))
    first, last = _month_bounds(month, _today(db, unit.project_id))
    start = datetime.combine(first, datetime.min.time(), tzinfo=zone)
    end = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    orders = db.execute(select(ServiceOrder.status, func.count(), func.coalesce(func.sum(ServiceOrder.total), 0))
                        .where(ServiceOrder.unit_id == unit.id, ServiceOrder.scheduled_date >= first,
                               ServiceOrder.scheduled_date <= last).group_by(ServiceOrder.status)).all()
    by_status = {s: {"count": c, "amount": str(money(t))} for s, c, t in orders}
    visitors = db.execute(select(GateEntry.entry_type, func.count()).where(
        GateEntry.unit_id == unit.id, GateEntry.created_at >= start, GateEntry.created_at < end)
        .group_by(GateEntry.entry_type)).all()
    bookings = db.execute(select(func.count()).select_from(AmenityBooking).where(
        AmenityBooking.unit_id == unit.id, AmenityBooking.starts_at >= start, AmenityBooking.starts_at < end,
        AmenityBooking.status.notin_(("cancelled", "rejected")))).scalar_one()
    out: dict[str, Any] = {
        "unit_id": unit.id, "month": first.strftime("%Y-%m"),
        "services": {"orders": by_status,
                     "delivered_spend": by_status.get("delivered", {}).get("amount", "0.00")},
        "visitors": {t: c for t, c in visitors}, "amenity_bookings": bookings,
    }
    hh = active_household(db, unit.id)
    if hh:
        out["reminders_due"] = db.execute(select(func.count()).select_from(HouseholdReminder).where(
            HouseholdReminder.household_id == hh.id, HouseholdReminder.status == "active",
            HouseholdReminder.due_date >= first, HouseholdReminder.due_date <= last)).scalar_one()
    if unit.id in ctx.unit_ids_for("view_dues"):
        out["dues_outstanding"] = str(billing.unit_outstanding(db, unit.id))
    return out


def household_calendar(db: Session, ctx: AccessContext, unit_id: uuid.UUID, start: date, end: date
                       ) -> list[dict[str, Any]]:
    from app.modules.essential_services.models import ServiceOrder

    unit = _unit(db, unit_id)
    _require(ctx, unit, "view_household")
    if end < start or (end - start).days > 92:
        raise ValidationFailed("Choose a range of up to 92 days")
    zone = tz(project_timezone(db, unit.project_id))
    s_dt = datetime.combine(start, datetime.min.time(), tzinfo=zone)
    e_dt = datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=zone)
    items: list[dict[str, Any]] = []
    hh = active_household(db, unit.id)
    if hh:
        for r in db.execute(select(HouseholdReminder).where(
                HouseholdReminder.household_id == hh.id, HouseholdReminder.status == "active",
                HouseholdReminder.due_date >= start, HouseholdReminder.due_date <= end)).scalars():
            items.append({"date": r.due_date, "type": "reminder", "title": r.title, "id": r.id,
                          "subtype": r.reminder_type})
    for b in db.execute(select(AmenityBooking).where(
            AmenityBooking.unit_id == unit.id, AmenityBooking.starts_at >= s_dt, AmenityBooking.starts_at < e_dt,
            AmenityBooking.status.in_(("pending_approval", "confirmed", "checked_in")))).scalars():
        items.append({"date": b.starts_at.astimezone(zone).date(), "type": "amenity_booking", "id": b.id,
                      "title": f"{b.amenity.name} {b.starts_at.astimezone(zone).strftime('%H:%M')}"})
    orders = db.execute(select(ServiceOrder).where(
        ServiceOrder.unit_id == unit.id, ServiceOrder.scheduled_date >= start, ServiceOrder.scheduled_date <= end,
        ServiceOrder.status.in_(("placed", "accepted", "out_for_delivery")))).scalars().all()
    per_day: dict[date, int] = defaultdict(int)
    for o in orders:
        if o.subscription_id:
            per_day[o.scheduled_date] += 1
        else:
            items.append({"date": o.scheduled_date, "type": "service_order", "id": o.id,
                          "title": f"{o.items[0].name if o.items else 'Order'} {o.slot_label or ''}".strip()})
    for d, n in per_day.items():
        items.append({"date": d, "type": "subscription_deliveries", "title": f"{n} scheduled deliveries"})
    for e, _r in db.execute(select(Event, EventRsvp).join(EventRsvp, EventRsvp.event_id == Event.id).where(
            EventRsvp.unit_id == unit.id, EventRsvp.response == "yes", Event.status == "published",
            Event.starts_at >= s_dt, Event.starts_at < e_dt)).all():
        items.append({"date": e.starts_at.astimezone(zone).date(), "type": "event", "id": e.id, "title": e.title})
    items.sort(key=lambda x: (x["date"], x["type"]))
    return [dict(i, date=i["date"].isoformat()) for i in items]


def list_owned(db: Session, ctx: AccessContext, model, unit_id: uuid.UUID | None, perm: str = "view_household",
               active_only: bool = True):
    """Rows of the *current* household of the user's units (a previous household's data is not shown)."""
    units = _units_for(ctx, perm, unit_id)
    hh_ids = [h.id for u in units if (h := active_household(db, u))]
    stmt = select(model).where(model.household_id.in_(hh_ids))
    if active_only and hasattr(model, "is_active"):
        stmt = stmt.where(model.is_active.is_(True))
    if model is HouseholdReminder:
        stmt = stmt.where(HouseholdReminder.status == "active").order_by(HouseholdReminder.due_date)
    else:
        stmt = stmt.order_by(model.created_at)
    return list(db.execute(stmt).scalars())

