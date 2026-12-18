"""Visitor passes and the gate console.

Flows:
* pre-approved: a resident creates a pass (numeric code + QR token); the guard verifies it and logs entry.
* walk-in: the guard logs a visitor for a unit; residents holding `approve_visitor` on that unit approve or reject
  in-app. Only residents of that unit can approve in-app; a guard who confirmed by phone records that separately
  (`phone_approved`) so the audit trail shows who decided.
* leave-at-gate deliveries: logged without entry; residents are told a parcel is waiting and mark it collected.

Guards see masked phone numbers unless they also hold `view_contact_details`.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext
from app.core.security import new_opaque_token, random_numeric_code
from app.core.utils import local_today, mask_phone, tz, utcnow
from app.modules.community.models import GateEntry, VisitorPass
from app.modules.community.schemas import GateDecisionIn, GateEntryIn, GateEntryOut, VisitorPassIn, VisitorPassOut
from app.modules.notifications.service import notify
from app.modules.platform_core.models import Unit
from app.modules.platform_core.recipients import unit_residents
from app.modules.platform_core.service import project_settings, project_timezone

GATE_PERM = "manage_gate"


def _unit(db: Session, unit_id: uuid.UUID) -> Unit:
    u = db.get(Unit, unit_id)
    if u is None:
        raise NotFound()
    return u


def _hhmm(value: str):
    h, m = value.split(":")
    return int(h), int(m)


def _unit_number(db: Session, unit_id: uuid.UUID | None) -> str | None:
    if unit_id is None:
        return None
    return db.execute(select(Unit.unit_number).where(Unit.id == unit_id)).scalar_one_or_none()


def _sees_contacts(ctx: AccessContext, project_id: uuid.UUID, unit_id: uuid.UUID | None) -> bool:
    if unit_id and unit_id in ctx.unit_ids:
        return True
    return ctx.can("view_contact_details", project_id=project_id)


# ===================================================================================================== passes


def create_pass(db: Session, ctx: AccessContext, data: VisitorPassIn) -> VisitorPass:
    unit = _unit(db, data.unit_id)
    ctx.require("approve_visitor", project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                visible_perm="view_units")
    s = project_settings(db, unit.project_id)
    zone = tz(project_timezone(db, unit.project_id))
    now = utcnow()
    if data.daily_start is not None and data.daily_end is not None and data.valid_from and data.valid_until:
        # Several days: from the first day's opening to the last day's closing, in the project's time zone.
        first, last = data.valid_from.astimezone(zone).date(), data.valid_until.astimezone(zone).date()
        if last < first:
            raise ValidationFailed("The last day must be on or after the first day")
        valid_from = datetime.combine(first, data.daily_start, tzinfo=zone)
        valid_until = datetime.combine(last, data.daily_end, tzinfo=zone)
    elif data.valid_from or data.valid_until:
        valid_from = data.valid_from or now
        valid_until = data.valid_until or valid_from + timedelta(hours=6)
    else:
        h, m = _hhmm(s.community.visitor_default_window_end)
        today = local_today(str(zone))
        valid_from = now
        valid_until = datetime(today.year, today.month, today.day, h, m, tzinfo=zone)
        if valid_until <= now:  # past today's window: give the rest of the evening tomorrow
            valid_until += timedelta(days=1)
    if valid_until <= now:
        raise ValidationFailed("valid_until must be in the future")
    if valid_until - valid_from > timedelta(days=30):
        raise ValidationFailed("A pass can be valid for at most 30 days")
    p = None
    for _ in range(10):
        candidate = VisitorPass(
            project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id, created_by=ctx.user_id,
            pass_type=data.pass_type, guest_name=data.guest_name.strip(), guest_phone=data.guest_phone,
            guest_count=data.guest_count, vehicle_number=(data.vehicle_number or "").upper() or None,
            valid_from=valid_from, valid_until=valid_until, daily_start=data.daily_start, daily_end=data.daily_end,
            single_use=data.single_use,
            max_uses=None if data.single_use else data.max_uses, code=random_numeric_code(s.community.gate_code_digits),
            token=new_opaque_token(24), status="active", notes=data.notes)
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
            p = candidate
            break
        except IntegrityError:
            continue  # code collision among active passes: draw again
    if p is None:
        raise ValidationFailed("Could not allocate a gate code; try again")
    audit(db, ctx, "visitor_pass.created", "visitor_pass", p.id, project_id=p.project_id,
          changes={"unit": unit.unit_number, "type": p.pass_type, "valid_from": p.valid_from, "valid_until": p.valid_until,
                   "daily": f"{p.daily_start:%H:%M}-{p.daily_end:%H:%M}" if p.daily_start else None})
    return p


def issue_staff_pass(db: Session, ctx: AccessContext, *, unit: Unit, link_id: uuid.UUID, name: str,
                     phone: str | None, days: int = 365) -> VisitorPass:
    """Recurring, multi-use pass for a domestic staff member linked to a household."""
    s = project_settings(db, unit.project_id)
    now = utcnow()
    for _ in range(10):
        p = VisitorPass(project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id, created_by=ctx.user_id,
                        pass_type="domestic_staff", guest_name=name, guest_phone=phone, guest_count=1,
                        valid_from=now, valid_until=now + timedelta(days=days), single_use=False, max_uses=None,
                        code=random_numeric_code(s.community.gate_code_digits), token=new_opaque_token(24),
                        status="active", domestic_staff_link_id=link_id)
        try:
            with db.begin_nested():
                db.add(p)
                db.flush()
            return p
        except IntegrityError:
            continue
    raise ValidationFailed("Could not allocate a gate code; try again")


def set_pass_status(db: Session, pass_id: uuid.UUID | None, status: str) -> None:
    """Suspend/reactivate/revoke a recurring pass. Reactivation draws a new code if the old one was reused."""
    p = db.get(VisitorPass, pass_id) if pass_id else None
    if p is None:
        return
    if status != "active":
        p.status = status
        db.flush()
        return
    digits = project_settings(db, p.project_id).community.gate_code_digits
    for _ in range(10):
        try:
            with db.begin_nested():
                p.status = "active"
                db.flush()
            return
        except IntegrityError:
            p.code = random_numeric_code(digits)
    raise ValidationFailed("Could not allocate a gate code; try again")


def pass_out(db: Session, ctx: AccessContext, p: VisitorPass, *, reveal_secret: bool = False) -> dict[str, Any]:
    o = VisitorPassOut.model_validate(p)
    o.unit_number = _unit_number(db, p.unit_id)
    if not reveal_secret:
        o.code = None
        o.token = None
    if not _sees_contacts(ctx, p.project_id, p.unit_id):
        o.guest_phone = mask_phone(p.guest_phone)
    return o.model_dump(mode="json")


def _resident_pass(db: Session, ctx: AccessContext, pass_id: uuid.UUID) -> VisitorPass:
    p = db.execute(select(VisitorPass).where(VisitorPass.id == pass_id).with_for_update()).scalar_one_or_none()
    if p is None or not ctx.can("approve_visitor", project_id=p.project_id, tower_id=p.tower_id, unit_id=p.unit_id):
        raise NotFound()
    return p


def revoke_pass(db: Session, ctx: AccessContext, pass_id: uuid.UUID) -> VisitorPass:
    p = _resident_pass(db, ctx, pass_id)
    if p.status != "active":
        raise InvalidTransition(f"Pass is {p.status}")
    p.status = "revoked"
    audit(db, ctx, "visitor_pass.revoked", "visitor_pass", p.id, project_id=p.project_id)
    return p


def my_passes(db: Session, ctx: AccessContext, unit_id: uuid.UUID | None, active_only: bool) -> list[VisitorPass]:
    units = ctx.unit_ids_for("approve_visitor")
    if unit_id:
        if unit_id not in units:
            raise NotFound()
        units = {unit_id}
    stmt = select(VisitorPass).where(VisitorPass.unit_id.in_(list(units)))
    if active_only:
        stmt = stmt.where(VisitorPass.status == "active", VisitorPass.valid_until > utcnow())
    return list(db.execute(stmt.order_by(VisitorPass.created_at.desc()).limit(200)).scalars())


def _find_pass(db: Session, project_id: uuid.UUID, code: str | None, token: str | None,
               lock: bool = False) -> VisitorPass | None:
    stmt = select(VisitorPass).where(VisitorPass.project_id == project_id)
    stmt = stmt.where(VisitorPass.token == token) if token else stmt.where(VisitorPass.code == code.strip(),
                                                                              VisitorPass.status == "active")
    if lock:
        stmt = stmt.with_for_update()
    return db.execute(stmt).scalar_one_or_none()


def _pass_problem(p: VisitorPass | None, now: datetime, zone: Any = None) -> str | None:
    if p is None:
        return "No matching pass"
    if p.status != "active":
        return f"Pass is {p.status}"
    if now > p.valid_until:
        return "Pass has expired"
    if p.daily_start is not None and p.daily_end is not None:
        zone = zone or tz(None)
        if now.astimezone(zone).date() < p.valid_from.astimezone(zone).date():
            return f"Pass is valid from {p.valid_from.astimezone(zone):%d %b}"
        if not (p.daily_start <= now.astimezone(zone).time() <= p.daily_end):
            return f"Pass is valid only between {p.daily_start:%H:%M} and {p.daily_end:%H:%M} each day"
    if now < p.valid_from:
        return "Pass is not valid yet"
    if not p.single_use and p.max_uses and p.use_count >= p.max_uses:
        return "Pass has no uses left"
    return None


def _zone(db: Session, project_id: uuid.UUID):
    return tz(project_timezone(db, project_id))


def verify(db: Session, ctx: AccessContext, project_id: uuid.UUID, code: str | None, token: str | None
           ) -> dict[str, Any]:
    ctx.require(GATE_PERM, project_id=project_id)
    p = _find_pass(db, project_id, code, token)
    now, zone = utcnow(), _zone(db, project_id)
    problem = _pass_problem(p, now, zone)
    audit(db, ctx, "gate.pass_verified", "visitor_pass", p.id if p else None, project_id=project_id,
          changes={"valid": problem is None, "reason": problem})
    if problem:
        return {"valid": False, "reason": problem}
    out: dict[str, Any] = {"valid": True, "pass": pass_out(db, ctx, p)}
    if p.daily_start is not None:
        day_of, days = pass_day(p, now, zone)
        out.update(day_of=day_of, days=days)
    return out


def pass_day(p: VisitorPass, now: datetime, zone: Any) -> tuple[int, int]:
    """Which day of a several-day pass `now` falls on, and how many days it covers (local dates)."""
    first, last = p.valid_from.astimezone(zone).date(), p.valid_until.astimezone(zone).date()
    return (now.astimezone(zone).date() - first).days + 1, (last - first).days + 1


# ===================================================================================================== entries


def entry_out(db: Session, ctx: AccessContext, e: GateEntry, grace_minutes: int | None = None) -> dict[str, Any]:
    o = GateEntryOut.model_validate(e)
    o.unit_number = _unit_number(db, e.unit_id)
    if not _sees_contacts(ctx, e.project_id, e.unit_id):
        o.visitor_phone = mask_phone(e.visitor_phone)
    if e.entered_at and not e.exited_at and e.expected_exit_at:
        grace = grace_minutes if grace_minutes is not None else project_settings(
            db, e.project_id).community.overstay_grace_minutes
        o.overstay = utcnow() > e.expected_exit_at + timedelta(minutes=grace)
    return o.model_dump(mode="json")


def log_entry(db: Session, ctx: AccessContext, data: GateEntryIn) -> GateEntry:
    ctx.require(GATE_PERM, project_id=data.project_id)
    now = utcnow()
    expected_exit = now + timedelta(minutes=data.expected_minutes) if data.expected_minutes else None
    if data.code or data.token:
        p = _find_pass(db, data.project_id, data.code, data.token, lock=True)
        problem = _pass_problem(p, now, _zone(db, data.project_id))
        if problem:
            raise ValidationFailed(problem)
        p.use_count += 1
        if p.single_use or (p.max_uses and p.use_count >= p.max_uses):
            p.status = "used"
        e = GateEntry(project_id=p.project_id, tower_id=p.tower_id, unit_id=p.unit_id, visitor_pass_id=p.id,
                      entry_type="domestic_staff" if p.pass_type == "domestic_staff" else
                      ("guest" if p.pass_type == "guest" else p.pass_type),
                      visitor_name=p.guest_name, visitor_phone=p.guest_phone,
                      vehicle_number=data.vehicle_number or p.vehicle_number, purpose=data.purpose,
                      approval_status="pre_approved", entered_at=now, expected_exit_at=expected_exit,
                      logged_by=ctx.user_id, domestic_staff_id=_staff_id_for_link(db, p.domestic_staff_link_id))
        db.add(e)
        db.flush()
        notify(db, unit_residents(db, p.unit_id, "approve_visitor"), title=f"{p.guest_name} has arrived",
               category="visitor", project_id=p.project_id, link="/visitors", entity_type="gate_entry",
               entity_id=e.id)
    else:
        unit = _unit(db, data.unit_id)
        if unit.project_id != data.project_id:
            raise NotFound()
        e = GateEntry(project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id,
                      entry_type="delivery" if data.leave_at_gate else data.entry_type,
                      visitor_name=data.visitor_name.strip(), visitor_phone=data.visitor_phone,
                      vehicle_number=(data.vehicle_number or "").upper() or None, company_name=data.company_name,
                      purpose=data.purpose, leave_at_gate=data.leave_at_gate, expected_exit_at=expected_exit,
                      logged_by=ctx.user_id)
        residents = unit_residents(db, unit.id, "approve_visitor")
        if data.leave_at_gate:
            e.approval_status = "not_required"
            db.add(e)
            db.flush()
            notify(db, residents, title=f"Parcel at the gate from {data.company_name or e.visitor_name}",
                   category="visitor", project_id=unit.project_id, link="/visitors", entity_type="gate_entry",
                   entity_id=e.id)
        else:
            e.approval_status = "pending"
            e.approval_requested_at = now
            db.add(e)
            db.flush()
            notify(db, residents, title=f"Visitor at the gate: {e.visitor_name}",
                   body=f"{e.company_name or ''} {e.purpose or ''}".strip() or "Approve or reject entry",
                   category="visitor", project_id=unit.project_id, link=f"/visitors/entries/{e.id}",
                   priority="urgent", entity_type="gate_entry", entity_id=e.id)
    audit(db, ctx, "gate.entry_logged", "gate_entry", e.id, project_id=e.project_id,
          changes={"type": e.entry_type, "approval": e.approval_status, "pass": str(e.visitor_pass_id or "")})
    return e


def _staff_id_for_link(db: Session, link_id: uuid.UUID | None) -> uuid.UUID | None:
    if link_id is None:
        return None
    from app.modules.household.models import DomesticStaffUnitLink

    return db.execute(select(DomesticStaffUnitLink.staff_id).where(DomesticStaffUnitLink.id == link_id)
                      ).scalar_one_or_none()


def _entry(db: Session, entry_id: uuid.UUID) -> GateEntry:
    e = db.execute(select(GateEntry).where(GateEntry.id == entry_id).with_for_update()).scalar_one_or_none()
    if e is None:
        raise NotFound()
    return e


def resident_decision(db: Session, ctx: AccessContext, entry_id: uuid.UUID, data: GateDecisionIn) -> GateEntry:
    """In-app approval: only residents of the unit (unit-scoped `approve_visitor`)."""
    e = _entry(db, entry_id)
    if e.unit_id not in ctx.unit_ids_for("approve_visitor"):
        if ctx.can(GATE_PERM, project_id=e.project_id) or ctx.can("view_visitor_logs", project_id=e.project_id):
            raise Forbidden("Only residents of the unit can approve in-app; use the phone-confirmation action")
        raise NotFound()
    return _decide(db, ctx, e, data, "approved" if data.approve else "rejected")


def phone_decision(db: Session, ctx: AccessContext, entry_id: uuid.UUID, data: GateDecisionIn) -> GateEntry:
    """The guard confirmed with the resident by phone (e.g. resident not on the app)."""
    e = _entry(db, entry_id)
    ctx.require(GATE_PERM, project_id=e.project_id)
    return _decide(db, ctx, e, data, "phone_approved" if data.approve else "phone_rejected",
                   allowed=("pending", "timed_out"))


def _decide(db: Session, ctx: AccessContext, e: GateEntry, data: GateDecisionIn, status: str,
            allowed: tuple[str, ...] = ("pending",)) -> GateEntry:
    if e.approval_status not in allowed:
        raise InvalidTransition(f"Entry is already {e.approval_status}")
    now = utcnow()
    e.approval_status = status
    e.approval_decided_by = ctx.user_id
    e.approval_decided_at = now
    if data.approve:
        e.entered_at = now
    if e.logged_by and e.logged_by != ctx.user_id:
        notify(db, [e.logged_by], title=f"{e.visitor_name}: {'ALLOW' if data.approve else 'DENY'} entry",
               body=data.note or "", category="visitor", project_id=e.project_id, priority="urgent",
               entity_type="gate_entry", entity_id=e.id)
    audit(db, ctx, f"gate.entry_{status}", "gate_entry", e.id, project_id=e.project_id,
          changes={"note": data.note})
    return e


def mark_exit(db: Session, ctx: AccessContext, entry_id: uuid.UUID) -> GateEntry:
    e = _entry(db, entry_id)
    ctx.require(GATE_PERM, project_id=e.project_id)
    if e.entered_at is None or e.exited_at is not None:
        raise InvalidTransition("Visitor is not inside")
    e.exited_at = utcnow()
    audit(db, ctx, "gate.exit", "gate_entry", e.id, project_id=e.project_id)
    return e


def mark_collected(db: Session, ctx: AccessContext, entry_id: uuid.UUID) -> GateEntry:
    e = _entry(db, entry_id)
    resident = e.unit_id in ctx.unit_ids_for("approve_visitor")
    if not resident and not ctx.can(GATE_PERM, project_id=e.project_id):
        raise NotFound()
    if not e.leave_at_gate or e.collected_at:
        raise InvalidTransition("Nothing to collect")
    e.collected_at = utcnow()
    audit(db, ctx, "gate.parcel_collected", "gate_entry", e.id, project_id=e.project_id)
    return e


def expected_today(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> list[VisitorPass]:
    ctx.require(GATE_PERM, project_id=project_id)
    now = utcnow()
    return list(db.execute(select(VisitorPass).where(
        VisitorPass.project_id == project_id, VisitorPass.status == "active", VisitorPass.valid_from <= now + timedelta(
            hours=12), VisitorPass.valid_until >= now).order_by(VisitorPass.valid_from)).scalars())


def active_inside(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> list[dict[str, Any]]:
    ctx.require(GATE_PERM, project_id=project_id)
    grace = project_settings(db, project_id).community.overstay_grace_minutes
    rows = db.execute(select(GateEntry).where(
        GateEntry.project_id == project_id, or_(GateEntry.approval_status.in_(("pending", "timed_out")), (
            GateEntry.entered_at.is_not(None) & GateEntry.exited_at.is_(None)), (
            GateEntry.leave_at_gate.is_(True) & GateEntry.collected_at.is_(None))))
                      .order_by(GateEntry.created_at.desc()).limit(500)).scalars()
    return [entry_out(db, ctx, e, grace) for e in rows]


def logs_stmt(ctx: AccessContext, *, project_id=None, unit_id=None, since: datetime | None = None):
    stmt = select(GateEntry).where(or_(ctx.clause(GateEntry, "view_visitor_logs"),
                                       GateEntry.unit_id.in_(list(ctx.unit_ids_for("view_visitor_logs")))))
    if project_id:
        stmt = stmt.where(GateEntry.project_id == project_id)
    if unit_id:
        stmt = stmt.where(GateEntry.unit_id == unit_id)
    if since:
        stmt = stmt.where(GateEntry.created_at >= since)
    return stmt.order_by(GateEntry.created_at.desc())


def get_entry_visible(db: Session, ctx: AccessContext, entry_id: uuid.UUID) -> GateEntry:
    e = db.get(GateEntry, entry_id)
    if e is None or not (e.unit_id in ctx.unit_ids_for("view_visitor_logs")
                         or e.unit_id in ctx.unit_ids_for("approve_visitor")
                         or ctx.can(GATE_PERM, project_id=e.project_id)
                         or ctx.can("view_visitor_logs", project_id=e.project_id, tower_id=e.tower_id,
                                    unit_id=e.unit_id)):
        raise NotFound()
    return e


# ===================================================================================================== jobs


def expire_passes(db: Session) -> int:
    res = db.execute(update(VisitorPass).where(VisitorPass.status == "active", VisitorPass.valid_until < utcnow())
                     .values(status="expired"))
    return res.rowcount or 0


def expire_pending_walkins(db: Session) -> int:
    """Walk-ins nobody answered within the configured timeout become `timed_out`: residents can no longer approve
    in-app, but the guard can still confirm by phone."""
    count = 0
    rows = db.execute(select(GateEntry).where(GateEntry.approval_status == "pending")
                      .with_for_update(skip_locked=True)).scalars().all()
    for e in rows:
        timeout = project_settings(db, e.project_id).community.walkin_approval_timeout_minutes
        if e.approval_requested_at and utcnow() - e.approval_requested_at > timedelta(minutes=timeout):
            e.approval_status = "timed_out"
            count += 1
    return count


def anonymise_visitor_data(db: Session) -> int:
    """Retention: strip visitor names/phones/vehicles older than `retention_visitor_days` (per project)."""
    from app.modules.platform_core.models import Project

    total = 0
    for project in db.execute(select(Project)).scalars():
        days = project_settings(db, project.id).retention_visitor_days
        cutoff = utcnow() - timedelta(days=days)
        r1 = db.execute(update(GateEntry).where(GateEntry.project_id == project.id, GateEntry.created_at < cutoff,
                                                GateEntry.anonymised_at.is_(None))
                        .values(visitor_name="(removed)", visitor_phone=None, vehicle_number=None,
                                anonymised_at=utcnow()))
        r2 = db.execute(update(VisitorPass).where(VisitorPass.project_id == project.id,
                                                  VisitorPass.valid_until < cutoff,
                                                  VisitorPass.anonymised_at.is_(None))
                        .values(guest_name="(removed)", guest_phone=None, vehicle_number=None,
                                anonymised_at=utcnow()))
        total += (r1.rowcount or 0) + (r2.rowcount or 0)
    if total:
        audit(db, None, "retention.visitor_anonymised", "gate_entry", None, changes={"rows": total},
              actor_type="system")
    return total
