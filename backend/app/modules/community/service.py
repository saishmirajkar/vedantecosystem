"""Community: amenities & bookings, notices, polls, events, incidents, emergency contacts, opt-in directory."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import audit
from app.core.errors import AppError, Conflict, Forbidden, InvalidTransition, NotFound, ValidationFailed
from app.core.scope import AccessContext, get_scoped_or_404
from app.core.utils import local_today, money, next_number, tz, utcnow
from app.modules.billing import service as billing
from app.modules.community.models import (
    ACTIVE_BOOKING_STATES,
    Amenity,
    AmenityBooking,
    CommunityIncident,
    DirectoryProfile,
    EmergencyContact,
    Event,
    EventRsvp,
    Notice,
    NoticeRead,
    Poll,
    PollBallot,
    PollOption,
    PollVote,
)
from app.modules.community.schemas import (
    AmenityIn,
    AmenityUpdate,
    BookingIn,
    DirectoryProfileIn,
    EmergencyContactIn,
    EventIn,
    IncidentIn,
    IncidentTransitionIn,
    NoticeIn,
    PollIn,
    RsvpIn,
    VoteIn,
)
from app.modules.notifications.service import notify
from app.modules.platform_core.approvals import ApprovalHandler, register_handler, request_approval
from app.modules.platform_core.models import (
    ActionApproval,
    Project,
    Role,
    RolePermission,
    Unit,
    User,
    UserRoleAssignment,
)
from app.modules.platform_core.recipients import users_with_permission
from app.modules.platform_core.service import project_settings, project_timezone


class FeeChanged(AppError):
    status_code = 409
    code = "fee_mismatch"


class DuesOverdue(AppError):
    status_code = 403
    code = "dues_overdue"


def _unit(db: Session, unit_id: uuid.UUID) -> Unit:
    u = db.get(Unit, unit_id)
    if u is None:
        raise NotFound()
    return u


def _require_unit(ctx: AccessContext, unit: Unit, perm: str) -> None:
    ctx.require(perm, project_id=unit.project_id, tower_id=unit.tower_id, unit_id=unit.id, visible_perm="view_units")


def check_fee(expected: Decimal | None, actual: Decimal, what: str) -> None:
    """Cost-bearing actions require the caller to confirm the exact fee they were shown."""
    if actual > 0 and (expected is None or money(expected) != money(actual)):
        raise FeeChanged(f"{what} costs {money(actual)}; confirm by sending expected_fee", details={"fee": str(actual)})


# ===================================================================================================== audiences


def project_residents(db: Session, project_id: uuid.UUID, perm: str = "view_community") -> list[dict[str, Any]]:
    """Unit-scoped grants in a project holding `perm`: [{user_id, unit_id, tower_id, role}]."""
    rows = db.execute(
        select(UserRoleAssignment.user_id, UserRoleAssignment.scope_id, Unit.tower_id, Role.key,
               UserRoleAssignment.permission_limit)
        .join(Role, Role.id == UserRoleAssignment.role_id)
        .join(RolePermission, RolePermission.role_id == Role.id)
        .join(Unit, Unit.id == UserRoleAssignment.scope_id)
        .where(UserRoleAssignment.is_active.is_(True), UserRoleAssignment.scope_type == "unit",
               UserRoleAssignment.project_id == project_id, RolePermission.permission_key == perm)
    ).all()
    return [{"user_id": u, "unit_id": s, "tower_id": t, "role": r} for u, s, t, r, lim in rows
            if lim is None or perm in lim]


def _matches(audience: dict[str, Any], tower_id: uuid.UUID | None, role: str) -> bool:
    scope = (audience or {}).get("scope", "all")
    if scope == "towers":
        return str(tower_id) in {str(t) for t in audience.get("tower_ids", [])}
    if scope == "owners":
        return role in ("resident_owner", "non_resident_owner")
    if scope == "tenants":
        return role == "tenant"
    return True


def audience_users(db: Session, project_id: uuid.UUID, audience: dict[str, Any], perm: str = "view_community"
                   ) -> list[uuid.UUID]:
    out: list[uuid.UUID] = []
    for r in project_residents(db, project_id, perm):
        if _matches(audience, r["tower_id"], r["role"]) and r["user_id"] not in out:
            out.append(r["user_id"])
    return out


def user_in_audience(ctx: AccessContext, project_id: uuid.UUID, audience: dict[str, Any]) -> bool:
    """Staff with project visibility see everything; residents only what targets their unit/role."""
    if any(g.scope_type in ("company", "project", "tower") and (g.scope_type == "company" or g.project_id == project_id)
           for g in ctx.grants if "view_community" in g.permissions):
        return True
    return any(g.project_id == project_id and "view_community" in g.permissions and
               _matches(audience, g.unit_tower_id, g.role_key) for g in ctx.grants if g.scope_type == "unit")


def _community_projects(ctx: AccessContext, perm: str = "view_community") -> set[uuid.UUID] | None:
    return ctx.project_ids_for(perm)


def _project_filter(ctx: AccessContext, column, perm: str = "view_community"):
    ids = _community_projects(ctx, perm)
    return None if ids is None else column.in_(ids)


# ===================================================================================================== amenities


def create_amenity(db: Session, ctx: AccessContext, data: AmenityIn) -> Amenity:
    ctx.require("manage_amenities", project_id=data.project_id, visible_perm="view_community")
    a = Amenity(**data.model_dump(), created_by=ctx.user_id)
    db.add(a)
    db.flush()
    audit(db, ctx, "amenity.created", "amenity", a.id, project_id=data.project_id, changes=data.model_dump(mode="json"))
    return a


def update_amenity(db: Session, ctx: AccessContext, amenity_id: uuid.UUID, data: AmenityUpdate) -> Amenity:
    a = get_scoped_or_404(db, ctx, Amenity, amenity_id, "view_community")
    ctx.require_on("manage_amenities", a)
    changes = data.model_dump(exclude_unset=True)
    for k, v in changes.items():
        setattr(a, k, v)
    if a.close_time <= a.open_time:
        raise ValidationFailed("close_time must be after open_time")
    audit(db, ctx, "amenity.updated", "amenity", a.id, project_id=a.project_id,
          changes={k: str(v) for k, v in changes.items()})
    return a


def _active_overlaps(db: Session, amenity_id: uuid.UUID, start: datetime, end: datetime) -> list[AmenityBooking]:
    return list(db.execute(select(AmenityBooking).where(
        AmenityBooking.amenity_id == amenity_id, AmenityBooking.status.in_(ACTIVE_BOOKING_STATES),
        AmenityBooking.starts_at < end, AmenityBooking.ends_at > start)).scalars())


def availability(db: Session, ctx: AccessContext, amenity_id: uuid.UUID, day: date) -> dict[str, Any]:
    a = get_scoped_or_404(db, ctx, Amenity, amenity_id, "view_community")
    zone = tz(project_timezone(db, a.project_id))
    start = datetime.combine(day, a.open_time, tzinfo=zone)
    close = datetime.combine(day, a.close_time, tzinfo=zone)
    bookings = _active_overlaps(db, a.id, start, close)
    blocked = day in (a.blackout_dates or [])
    slots = []
    cur = start
    now = utcnow()
    while cur + timedelta(minutes=a.slot_minutes) <= close:
        nxt = cur + timedelta(minutes=a.slot_minutes)
        overlapping = [b for b in bookings if b.starts_at < nxt and b.ends_at > cur]
        if a.booking_mode == "exclusive":
            remaining = 0 if overlapping else 1
        else:
            remaining = max(0, a.capacity - sum(b.participants + b.guests for b in overlapping))
        slots.append({"starts_at": cur.isoformat(), "ends_at": nxt.isoformat(),
                      "available": remaining > 0 and not blocked and cur > now, "remaining": remaining})
        cur = nxt
    return {"amenity_id": a.id, "date": day, "blackout": blocked, "fee_per_slot": a.fee, "slots": slots}


def _period_bounds(local_start: datetime, period: str) -> tuple[datetime, datetime]:
    d = local_start.date()
    if period == "day":
        s = d
        e = d + timedelta(days=1)
    elif period == "month":
        s = d.replace(day=1)
        e = (s + timedelta(days=32)).replace(day=1)
    else:
        s = d - timedelta(days=d.weekday())
        e = s + timedelta(days=7)
    zone = local_start.tzinfo
    return datetime.combine(s, datetime.min.time(), tzinfo=zone), datetime.combine(e, datetime.min.time(), tzinfo=zone)


def booking_fee(a: Amenity, start: datetime, end: datetime) -> Decimal:
    slots = int((end - start).total_seconds() // 60) // a.slot_minutes
    return money(a.fee * slots)


def create_booking(db: Session, ctx: AccessContext, data: BookingIn) -> AmenityBooking:
    unit = _unit(db, data.unit_id)
    _require_unit(ctx, unit, "book_amenity")
    a = db.execute(select(Amenity).where(Amenity.id == data.amenity_id).with_for_update()).scalar_one_or_none()
    if a is None or a.project_id != unit.project_id or not ctx.can("view_community", project_id=a.project_id,
                                                                   tower_id=a.tower_id):
        raise NotFound()
    if not a.is_active:
        raise ValidationFailed("This amenity is not available for booking")
    if a.tower_id and a.tower_id != unit.tower_id:
        raise ValidationFailed("This amenity is reserved for residents of another tower")
    zone = tz(project_timezone(db, a.project_id))
    ls, le = data.starts_at.astimezone(zone), data.ends_at.astimezone(zone)
    now = utcnow()
    minutes = int((data.ends_at - data.starts_at).total_seconds() // 60)
    offset = int((datetime.combine(ls.date(), ls.time()) - datetime.combine(ls.date(), a.open_time)).total_seconds()
                 // 60)
    if data.starts_at <= now:
        raise ValidationFailed("Bookings must start in the future")
    if ls.date() != le.date() or ls.time() < a.open_time or le.time() > a.close_time or (
            le.time() == datetime.min.time() and le.date() != ls.date()):
        raise ValidationFailed(f"Open {a.open_time.strftime('%H:%M')}–{a.close_time.strftime('%H:%M')} on the same day")
    if minutes % a.slot_minutes or offset % a.slot_minutes:
        raise ValidationFailed(f"Bookings use {a.slot_minutes}-minute slots starting from opening time")
    if ls.date() > local_today(str(zone)) + timedelta(days=a.advance_days):
        raise ValidationFailed(f"Bookings open {a.advance_days} days in advance")
    if ls.date() in (a.blackout_dates or []):
        raise ValidationFailed("The amenity is closed on this date")
    if data.guests and not a.guests_allowed:
        raise ValidationFailed("Guests are not allowed at this amenity")
    if a.booking_mode == "shared" and data.participants + data.guests > a.capacity:
        raise ValidationFailed(f"Capacity is {a.capacity}")
    s = project_settings(db, a.project_id)
    if s.billing.overdue_amenity_restriction:
        overdue = billing.overdue_amount(db, unit.id, local_today(str(zone)))
        if overdue > s.billing.overdue_restriction_min_amount:
            raise DuesOverdue("Amenity booking is paused while dues are overdue; please clear them first",
                              details={"overdue": str(overdue)})
    if a.max_bookings_per_unit:
        ps, pe = _period_bounds(ls, a.limit_period)
        used = db.execute(select(func.count()).select_from(AmenityBooking).where(
            AmenityBooking.amenity_id == a.id, AmenityBooking.unit_id == unit.id,
            AmenityBooking.status.in_(ACTIVE_BOOKING_STATES + ("completed",)),
            AmenityBooking.starts_at >= ps, AmenityBooking.starts_at < pe)).scalar_one()
        if used >= a.max_bookings_per_unit:
            raise ValidationFailed(f"Limit of {a.max_bookings_per_unit} booking(s) per {a.limit_period} reached")
    if a.booking_mode == "shared":
        taken = sum(b.participants + b.guests for b in _active_overlaps(db, a.id, data.starts_at, data.ends_at))
        if taken + data.participants + data.guests > a.capacity:
            raise Conflict("Not enough capacity left in this slot")
    fee = booking_fee(a, data.starts_at, data.ends_at)
    check_fee(data.expected_fee, fee, "This booking")
    project = db.get(Project, a.project_id)
    b = AmenityBooking(number=next_number(db, f"bk:{project.code}", f"BK-{project.code}"), project_id=a.project_id,
                       amenity_id=a.id, unit_id=unit.id, booked_by=ctx.user_id, starts_at=data.starts_at,
                       ends_at=data.ends_at, is_exclusive=a.booking_mode == "exclusive",
                       participants=data.participants, guests=data.guests, fee=fee, deposit=a.deposit,
                       status="pending_approval" if a.requires_approval else "confirmed", notes=data.notes,
                       created_by=ctx.user_id)
    try:
        with db.begin_nested():
            db.add(b)
            db.flush()
    except IntegrityError as e:
        raise Conflict("That slot was just booked by someone else; pick another slot") from e
    if a.requires_approval:
        ap = request_approval(db, ctx, action_type="amenity_booking.approve",
                              title=f"{a.name} booking {b.number} for {unit.unit_number}",
                              params={"booking_id": str(b.id), "starts_at": b.starts_at.isoformat(), "fee": str(fee)},
                              required_permission="manage_amenities", project_id=a.project_id, unit_id=unit.id,
                              entity_type="amenity_booking", entity_id=b.id, expires_in_hours=72)
        b.approval_id = ap.id
    else:
        _charge_booking(db, b, ctx.user_id)
    audit(db, ctx, "amenity_booking.created", "amenity_booking", b.id, project_id=a.project_id,
          changes={"amenity": a.name, "starts_at": b.starts_at, "fee": fee, "status": b.status})
    return b


def _charge_booking(db: Session, b: AmenityBooking, actor: uuid.UUID | None) -> None:
    if b.fee > 0 and b.charged_at is None:
        billing.post_charge(db, unit_id=b.unit_id, charge_code="amenity_booking",
                            description=f"{b.amenity.name} booking {b.number}", amount=b.fee,
                            source_type="amenity_booking", source_id=b.id, actor_id=actor)
        b.charged_at = utcnow()


def _approve_booking(db: Session, ctx: AccessContext, a: ActionApproval) -> dict[str, Any]:
    b = db.execute(select(AmenityBooking).where(AmenityBooking.id == uuid.UUID(a.params["booking_id"]))
                   .with_for_update(of=AmenityBooking)).scalar_one()
    if b.status != "pending_approval":
        raise InvalidTransition(f"Booking is {b.status}")
    b.status = "confirmed"
    _charge_booking(db, b, ctx.user_id)
    if b.booked_by:
        notify(db, [b.booked_by], title=f"Booking {b.number} confirmed", category="amenity", project_id=b.project_id,
               link=f"/bookings/{b.id}")
    return {"booking_id": str(b.id), "status": b.status}


def _reject_booking(db: Session, ctx: AccessContext, a: ActionApproval) -> None:
    b = db.get(AmenityBooking, uuid.UUID(a.params["booking_id"]))
    if b and b.status == "pending_approval":
        b.status = "rejected"
        b.cancel_reason = a.decision_note
        if b.booked_by:
            notify(db, [b.booked_by], title=f"Booking {b.number} declined", body=a.decision_note or "",
                   category="amenity", project_id=b.project_id)


register_handler(ApprovalHandler("amenity_booking.approve", execute=_approve_booking, on_reject=_reject_booking))


def _get_booking(db: Session, ctx: AccessContext, booking_id: uuid.UUID) -> AmenityBooking:
    b = db.execute(select(AmenityBooking).where(AmenityBooking.id == booking_id).with_for_update(of=AmenityBooking)
                   ).scalar_one_or_none()
    if b is None or not (ctx.can_on("manage_amenities", b) or ctx.can_on("book_amenity", b)
                         and b.unit_id in ctx.unit_ids):
        raise NotFound()
    return b


def cancel_booking(db: Session, ctx: AccessContext, booking_id: uuid.UUID, reason: str | None) -> AmenityBooking:
    b = _get_booking(db, ctx, booking_id)
    staff = ctx.can_on("override_booking", b) or ctx.can_on("manage_amenities", b)
    if b.status not in ("requested", "pending_approval", "confirmed"):
        raise InvalidTransition(f"Booking is {b.status}")
    if not staff and b.starts_at <= utcnow():
        raise InvalidTransition("The booking has already started")
    late = b.starts_at - utcnow() < timedelta(hours=b.amenity.cancellation_hours)
    b.status = "cancelled"
    b.cancel_reason = reason or ("Cancelled by management" if staff else "Cancelled by resident")
    refund = staff or not late
    if b.charged_at and refund:
        billing.reverse_charge(db, source_type="amenity_booking", source_id=b.id, reason="booking cancelled",
                               actor_id=ctx.user_id)
    if b.approval_id:
        ap = db.get(ActionApproval, b.approval_id)
        if ap and ap.status == "pending":
            ap.status = "cancelled"
    if staff and b.booked_by and b.booked_by != ctx.user_id:
        notify(db, [b.booked_by], title=f"Booking {b.number} cancelled", body=b.cancel_reason, category="amenity",
               project_id=b.project_id, priority="high")
    audit(db, ctx, "amenity_booking.cancelled", "amenity_booking", b.id, project_id=b.project_id,
          changes={"reason": b.cancel_reason, "fee_refunded": bool(b.charged_at and refund)})
    return b


def booking_staff_action(db: Session, ctx: AccessContext, booking_id: uuid.UUID, action: str) -> AmenityBooking:
    b = _get_booking(db, ctx, booking_id)
    if not (ctx.can_on("manage_amenities", b) or (action == "check_in" and ctx.can_on("manage_gate", b))):
        raise Forbidden()
    now = utcnow()
    if action == "check_in":
        if b.status != "confirmed" or now < b.starts_at - timedelta(minutes=30) or now > b.ends_at:
            raise InvalidTransition("Check-in opens 30 minutes before the slot")
        b.status, b.checked_in_at = "checked_in", now
    elif action == "complete":
        if b.status not in ("confirmed", "checked_in"):
            raise InvalidTransition(f"Booking is {b.status}")
        b.status = "completed"
    elif action == "no_show":
        if b.status != "confirmed" or now < b.starts_at:
            raise InvalidTransition("No-show can be marked after the slot starts")
        b.status = "no_show"
    audit(db, ctx, f"amenity_booking.{action}", "amenity_booking", b.id, project_id=b.project_id)
    return b


def booking_out(db: Session, b: AmenityBooking) -> dict[str, Any]:
    from app.modules.community.schemas import BookingOut

    o = BookingOut.model_validate(b)
    o.amenity_name = b.amenity.name
    o.unit_number = db.execute(select(Unit.unit_number).where(Unit.id == b.unit_id)).scalar_one_or_none()
    return o.model_dump(mode="json")


def bookings_stmt(db: Session, ctx: AccessContext, *, project_id=None, amenity_id=None, unit_id=None, status=None,
                  upcoming: bool = False):
    stmt = select(AmenityBooking).where(or_(ctx.clause(AmenityBooking, "manage_amenities"),
                                            AmenityBooking.unit_id.in_(list(ctx.unit_ids_for("book_amenity")))))
    if project_id:
        stmt = stmt.where(AmenityBooking.project_id == project_id)
    if amenity_id:
        stmt = stmt.where(AmenityBooking.amenity_id == amenity_id)
    if unit_id:
        stmt = stmt.where(AmenityBooking.unit_id == unit_id)
    if status:
        stmt = stmt.where(AmenityBooking.status == status)
    if upcoming:
        stmt = stmt.where(AmenityBooking.ends_at >= utcnow())
    return stmt.order_by(AmenityBooking.starts_at.desc())


# ===================================================================================================== notices


def create_notice(db: Session, ctx: AccessContext, data: NoticeIn) -> Notice:
    ctx.require("publish_notice", project_id=data.project_id, visible_perm="view_community")
    now = utcnow()
    publish_at = data.publish_at or now
    n = Notice(project_id=data.project_id, title=data.title, body=data.body, category=data.category,
               audience=data.audience.model_dump(mode="json"), is_urgent=data.is_urgent, is_pinned=data.is_pinned,
               publish_at=publish_at, expires_at=data.expires_at, attachment_ids=data.attachment_ids,
               status="scheduled" if publish_at > now else "published", created_by=ctx.user_id)
    db.add(n)
    db.flush()
    if n.status == "published":
        _deliver_notice(db, n)
    audit(db, ctx, "notice.created", "notice", n.id, project_id=n.project_id,
          changes={"title": n.title, "audience": n.audience, "status": n.status})
    return n


def _deliver_notice(db: Session, n: Notice) -> None:
    users = audience_users(db, n.project_id, n.audience)
    n.recipients_count = len(users)
    notify(db, users, title=("URGENT: " if n.is_urgent else "") + n.title, body=n.body[:300], category="notice",
           project_id=n.project_id, link=f"/notices/{n.id}", priority="urgent" if n.is_urgent else "normal",
           entity_type="notice", entity_id=n.id)


def publish_due_notices(db: Session) -> int:
    rows = db.execute(select(Notice).where(Notice.status == "scheduled", Notice.publish_at <= utcnow())
                      .with_for_update(skip_locked=True)).scalars().all()
    for n in rows:
        n.status = "published"
        _deliver_notice(db, n)
    return len(rows)


def list_notices(db: Session, ctx: AccessContext, project_id: uuid.UUID | None, include_all: bool = False
                 ) -> list[dict[str, Any]]:
    from app.modules.community.schemas import NoticeOut

    stmt = select(Notice)
    flt = _project_filter(ctx, Notice.project_id)
    if flt is not None:
        stmt = stmt.where(flt)
    if project_id:
        stmt = stmt.where(Notice.project_id == project_id)
    now = utcnow()
    staff_projects = ctx.project_ids_for("publish_notice")
    rows = db.execute(stmt.order_by(Notice.is_pinned.desc(), Notice.publish_at.desc()).limit(200)).scalars().all()
    read = set(db.execute(select(NoticeRead.notice_id).where(NoticeRead.user_id == ctx.user_id)).scalars())
    out = []
    for n in rows:
        is_staff = staff_projects is None or n.project_id in staff_projects
        if not (is_staff and include_all):
            if n.status != "published" or n.publish_at > now or (n.expires_at and n.expires_at < now):
                continue
            if not user_in_audience(ctx, n.project_id, n.audience):
                continue
        o = NoticeOut.model_validate(n)
        o.is_read = n.id in read
        out.append(o.model_dump(mode="json"))
    return out


def _get_notice(db: Session, ctx: AccessContext, notice_id: uuid.UUID) -> Notice:
    n = db.get(Notice, notice_id)
    if n is None or not ctx.can("view_community", project_id=n.project_id):
        raise NotFound()
    if not ctx.can("publish_notice", project_id=n.project_id) and (
            n.status != "published" or not user_in_audience(ctx, n.project_id, n.audience)):
        raise NotFound()
    return n


def mark_notice_read(db: Session, ctx: AccessContext, notice_id: uuid.UUID) -> None:
    n = _get_notice(db, ctx, notice_id)
    db.execute(pg_insert(NoticeRead).values(id=uuid.uuid4(), notice_id=n.id, user_id=ctx.user_id)
               .on_conflict_do_nothing())


def notice_reads(db: Session, ctx: AccessContext, notice_id: uuid.UUID) -> dict[str, Any]:
    n = _get_notice(db, ctx, notice_id)
    ctx.require("publish_notice", project_id=n.project_id)
    count = db.execute(select(func.count()).select_from(NoticeRead).where(NoticeRead.notice_id == n.id)).scalar_one()
    return {"notice_id": n.id, "recipients": n.recipients_count, "reads": count,
            "read_rate": round(100 * count / n.recipients_count, 1) if n.recipients_count else None}


# ===================================================================================================== polls


def create_poll(db: Session, ctx: AccessContext, data: PollIn) -> Poll:
    ctx.require("create_poll", project_id=data.project_id, visible_perm="view_community")
    if data.selection == "multiple" and data.max_choices and data.max_choices > len(data.options):
        raise ValidationFailed("max_choices exceeds the number of options")
    basis = data.voting_basis or project_settings(db, data.project_id).community.poll_default_basis
    opens = data.opens_at or utcnow()
    p = Poll(project_id=data.project_id, title=data.title, description=data.description, selection=data.selection,
             max_choices=data.max_choices if data.selection == "multiple" else 1, voting_basis=basis,
             audience=data.audience.model_dump(mode="json"), opens_at=opens, closes_at=data.closes_at,
             results_visibility=data.results_visibility, is_anonymous=data.is_anonymous, created_by=ctx.user_id)
    db.add(p)
    db.flush()
    for i, label in enumerate(data.options):
        db.add(PollOption(poll_id=p.id, label=label.strip(), sort_order=i))
    db.flush()
    db.refresh(p)
    notify(db, audience_users(db, p.project_id, p.audience, "vote_poll"), title=f"New poll: {p.title}",
           category="poll", project_id=p.project_id, link=f"/polls/{p.id}", entity_type="poll", entity_id=p.id)
    audit(db, ctx, "poll.created", "poll", p.id, project_id=p.project_id, changes={"title": p.title, "basis": basis})
    return p


def _poll_open(p: Poll) -> bool:
    now = utcnow()
    return p.status == "open" and p.opens_at <= now < p.closes_at


def _get_poll(db: Session, ctx: AccessContext, poll_id: uuid.UUID) -> Poll:
    p = db.get(Poll, poll_id)
    if p is None or not ctx.can("view_community", project_id=p.project_id) or not (
            ctx.can("create_poll", project_id=p.project_id) or user_in_audience(ctx, p.project_id, p.audience)):
        raise NotFound()
    return p


def vote(db: Session, ctx: AccessContext, poll_id: uuid.UUID, data: VoteIn) -> dict[str, Any]:
    p = _get_poll(db, ctx, poll_id)
    if not _poll_open(p):
        raise InvalidTransition("Voting is closed")
    option_ids = {o.id for o in p.options}
    chosen = list(dict.fromkeys(data.option_ids))
    if not set(chosen) <= option_ids:
        raise ValidationFailed("Unknown option")
    if p.selection == "single" and len(chosen) != 1:
        raise ValidationFailed("Choose exactly one option")
    if p.selection == "multiple" and p.max_choices and len(chosen) > p.max_choices:
        raise ValidationFailed(f"Choose at most {p.max_choices} options")
    eligible_units = [g.scope_id for g in ctx.grants if g.scope_type == "unit" and g.project_id == p.project_id
                      and "vote_poll" in g.permissions and _matches(p.audience, g.unit_tower_id, g.role_key)]
    if not eligible_units:
        raise Forbidden("You are not eligible to vote in this poll")
    if p.voting_basis == "unit":
        unit_id = data.unit_id or (eligible_units[0] if len(set(eligible_units)) == 1 else None)
        if unit_id is None:
            raise ValidationFailed("Choose which unit you are voting for")
        if unit_id not in eligible_units:
            raise Forbidden("You cannot vote for this unit")
        voter_key = unit_id
    else:
        unit_id = data.unit_id if data.unit_id in eligible_units else eligible_units[0]
        voter_key = ctx.user_id
    ballot = PollBallot(poll_id=p.id, voter_key=voter_key, unit_id=unit_id, user_id=ctx.user_id)
    try:
        with db.begin_nested():
            db.add(ballot)
            db.flush()
    except IntegrityError as e:
        raise Conflict("This unit has already voted" if p.voting_basis == "unit" else "You have already voted") from e
    for oid in chosen:
        db.add(PollVote(ballot_id=ballot.id, poll_id=p.id, option_id=oid))
    db.flush()
    audit(db, ctx, "poll.voted", "poll", p.id, project_id=p.project_id,
          changes=None if p.is_anonymous else {"unit_id": unit_id})
    return {"poll_id": p.id, "recorded": True}


def poll_results(db: Session, ctx: AccessContext, poll_id: uuid.UUID) -> dict[str, Any]:
    p = _get_poll(db, ctx, poll_id)
    staff = ctx.can("create_poll", project_id=p.project_id)
    closed = not _poll_open(p) and utcnow() >= p.closes_at or p.status == "closed"
    my_keys = {ctx.user_id} | {g.scope_id for g in ctx.grants if g.scope_type == "unit"}
    voted = db.execute(select(PollBallot.id).where(PollBallot.poll_id == p.id,
                                                   PollBallot.voter_key.in_(list(my_keys)))).first() is not None
    out: dict[str, Any] = {"poll_id": p.id, "title": p.title, "status": "closed" if closed else p.status,
                           "closes_at": p.closes_at, "voting_basis": p.voting_basis, "has_voted": voted,
                           "options": [{"id": o.id, "label": o.label} for o in p.options], "results": None}
    if staff or closed or p.results_visibility == "live":
        counts = dict(db.execute(select(PollVote.option_id, func.count()).where(PollVote.poll_id == p.id)
                                 .group_by(PollVote.option_id)).all())
        ballots = db.execute(select(func.count()).select_from(PollBallot).where(PollBallot.poll_id == p.id)
                             ).scalar_one()
        out["results"] = {"ballots": ballots, "counts": {str(o.id): counts.get(o.id, 0) for o in p.options}}
    return out


def close_poll(db: Session, ctx: AccessContext | None, poll_id: uuid.UUID) -> Poll:
    p = db.get(Poll, poll_id)
    if p is None:
        raise NotFound()
    if ctx is not None:
        ctx.require("create_poll", project_id=p.project_id, visible_perm="view_community")
    if p.status == "closed":
        raise InvalidTransition("Already closed")
    p.status = "closed"
    if p.closes_at > utcnow():
        p.closes_at = utcnow()
    notify(db, audience_users(db, p.project_id, p.audience, "vote_poll"), title=f"Poll closed: {p.title}",
           body="Results are available.", category="poll", project_id=p.project_id, link=f"/polls/{p.id}")
    audit(db, ctx, "poll.closed", "poll", p.id, project_id=p.project_id, actor_type=None if ctx else "system")
    return p


def close_due_polls(db: Session) -> int:
    ids = list(db.execute(select(Poll.id).where(Poll.status == "open", Poll.closes_at <= utcnow())).scalars())
    for pid in ids:
        close_poll(db, None, pid)
    return len(ids)


def list_polls(db: Session, ctx: AccessContext, project_id: uuid.UUID | None) -> list[dict[str, Any]]:
    stmt = select(Poll)
    flt = _project_filter(ctx, Poll.project_id)
    if flt is not None:
        stmt = stmt.where(flt)
    if project_id:
        stmt = stmt.where(Poll.project_id == project_id)
    out = []
    for p in db.execute(stmt.order_by(Poll.closes_at.desc()).limit(100)).scalars():
        if ctx.can("create_poll", project_id=p.project_id) or user_in_audience(ctx, p.project_id, p.audience):
            out.append(poll_results(db, ctx, p.id))
    return out


# ===================================================================================================== events


def create_event(db: Session, ctx: AccessContext, data: EventIn) -> Event:
    ctx.require("manage_events", project_id=data.project_id, visible_perm="view_community")
    e = Event(**data.model_dump(), created_by=ctx.user_id)
    db.add(e)
    db.flush()
    notify(db, audience_users(db, e.project_id, {"scope": "all"}, "rsvp_event"), title=f"New event: {e.title}",
           body=f"{e.venue or ''} {e.starts_at.isoformat()}", category="event", project_id=e.project_id,
           link=f"/events/{e.id}")
    audit(db, ctx, "event.created", "event", e.id, project_id=e.project_id, changes={"title": e.title})
    return e


def _attending(db: Session, event_id: uuid.UUID) -> int:
    return int(db.execute(select(func.coalesce(func.sum(EventRsvp.attendees), 0)).where(
        EventRsvp.event_id == event_id, EventRsvp.response == "yes")).scalar_one())


def rsvp(db: Session, ctx: AccessContext, event_id: uuid.UUID, data: RsvpIn) -> EventRsvp:
    e = db.execute(select(Event).where(Event.id == event_id).with_for_update()).scalar_one_or_none()
    if e is None or not ctx.can("view_community", project_id=e.project_id):
        raise NotFound()
    unit = _unit(db, data.unit_id)
    if unit.project_id != e.project_id:
        raise NotFound()
    _require_unit(ctx, unit, "rsvp_event")
    if e.status != "published" or e.starts_at <= utcnow():
        raise InvalidTransition("RSVPs are closed for this event")
    existing = db.execute(select(EventRsvp).where(EventRsvp.event_id == e.id, EventRsvp.unit_id == unit.id)
                          .with_for_update()).scalar_one_or_none()
    prev_yes = existing.attendees if existing and existing.response == "yes" else 0
    new_yes = data.attendees if data.response == "yes" else 0
    if e.capacity and _attending(db, e.id) - prev_yes + new_yes > e.capacity:
        raise Conflict("The event is full")
    fee = money(e.fee * new_yes)
    if existing and existing.charged_at and (new_yes != prev_yes):
        billing.reverse_charge(db, source_type="event_rsvp", source_id=existing.id, reason="RSVP changed",
                               actor_id=ctx.user_id)
        db.delete(existing)
        db.flush()
        existing = None
    if fee > 0 and (existing is None or existing.charged_at is None):
        check_fee(data.expected_fee, fee, "This RSVP")
    if existing is None:
        existing = EventRsvp(event_id=e.id, project_id=e.project_id, unit_id=unit.id, user_id=ctx.user_id)
        db.add(existing)
    existing.response, existing.attendees, existing.user_id = data.response, data.attendees, ctx.user_id
    db.flush()
    if fee > 0 and existing.charged_at is None:
        billing.post_charge(db, unit_id=unit.id, charge_code="misc", description=f"Event: {e.title} x{new_yes}",
                            amount=fee, source_type="event_rsvp", source_id=existing.id, actor_id=ctx.user_id)
        existing.charged_at = utcnow()
    return existing


def cancel_event(db: Session, ctx: AccessContext, event_id: uuid.UUID) -> Event:
    e = get_scoped_or_404(db, ctx, Event, event_id, "view_community")
    ctx.require_on("manage_events", e)
    if e.status != "published":
        raise InvalidTransition(f"Event is {e.status}")
    e.status = "cancelled"
    rsvps = db.execute(select(EventRsvp).where(EventRsvp.event_id == e.id)).scalars().all()
    for r in rsvps:
        if r.charged_at:
            billing.reverse_charge(db, source_type="event_rsvp", source_id=r.id, reason="event cancelled",
                                   actor_id=ctx.user_id)
    notify(db, list({r.user_id for r in rsvps if r.response != "no"}), title=f"Event cancelled: {e.title}",
           category="event", project_id=e.project_id, priority="high")
    audit(db, ctx, "event.cancelled", "event", e.id, project_id=e.project_id)
    return e


def list_events(db: Session, ctx: AccessContext, project_id: uuid.UUID | None, upcoming: bool = True
                ) -> list[dict[str, Any]]:
    from app.modules.community.schemas import EventOut

    stmt = select(Event)
    flt = _project_filter(ctx, Event.project_id)
    if flt is not None:
        stmt = stmt.where(flt)
    if project_id:
        stmt = stmt.where(Event.project_id == project_id)
    if upcoming:
        stmt = stmt.where(Event.ends_at >= utcnow())
    mine = {r.event_id: r for r in db.execute(select(EventRsvp).where(
        EventRsvp.unit_id.in_(list(ctx.unit_ids)))).scalars()} if ctx.unit_ids else {}
    out = []
    for e in db.execute(stmt.order_by(Event.starts_at).limit(100)).scalars():
        o = EventOut.model_validate(e)
        o.attending = _attending(db, e.id)
        if e.id in mine:
            o.my_rsvp = {"response": mine[e.id].response, "attendees": mine[e.id].attendees}
        out.append(o.model_dump(mode="json"))
    return out


def event_reminders(db: Session) -> int:
    soon = utcnow() + timedelta(hours=24)
    rows = db.execute(select(Event).where(Event.status == "published", Event.reminder_sent_at.is_(None),
                                          Event.starts_at <= soon, Event.starts_at > utcnow())).scalars().all()
    for e in rows:
        users = list(db.execute(select(EventRsvp.user_id).where(EventRsvp.event_id == e.id,
                                                                EventRsvp.response == "yes")).scalars())
        notify(db, users, title=f"Reminder: {e.title}", body=e.starts_at.isoformat(), category="event",
               project_id=e.project_id)
        e.reminder_sent_at = utcnow()
    return len(rows)


# ===================================================================================================== incidents


def report_incident(db: Session, ctx: AccessContext, data: IncidentIn) -> CommunityIncident:
    tower_id = None
    if data.unit_id:
        unit = _unit(db, data.unit_id)
        if unit.project_id != data.project_id:
            raise NotFound()
        _require_unit(ctx, unit, "report_incident")
        tower_id = unit.tower_id
    else:
        resident_ok = any(g.project_id == data.project_id and "report_incident" in g.permissions for g in ctx.grants)
        if not (resident_ok or ctx.can("report_incident", project_id=data.project_id)):
            ctx.require("report_incident", project_id=data.project_id)
    project = db.get(Project, data.project_id)
    alert = data.is_alert or data.incident_type == "alert"
    inc = CommunityIncident(number=next_number(db, f"inc:{project.code}", f"INC-{project.code}"),
                            project_id=data.project_id, tower_id=tower_id, unit_id=data.unit_id,
                            reported_by=ctx.user_id, incident_type=data.incident_type, description=data.description,
                            location=data.location, severity="critical" if alert else data.severity, is_alert=alert,
                            created_by=ctx.user_id)
    db.add(inc)
    db.flush()
    recipients = set(users_with_permission(db, "manage_incidents", project_id=data.project_id, include_company=False))
    if alert:
        recipients |= set(users_with_permission(db, "manage_gate", project_id=data.project_id, include_company=False))
    notify(db, list(recipients - {ctx.user_id}),
           title=("EMERGENCY ALERT" if alert else f"Incident {inc.number}") + f": {data.incident_type}",
           body=f"{data.location or ''} {data.description}"[:300], category="incident", project_id=data.project_id,
           link=f"/incidents/{inc.id}", priority="urgent" if alert or data.severity == "critical" else "high",
           entity_type="incident", entity_id=inc.id)
    audit(db, ctx, "incident.reported", "incident", inc.id, project_id=data.project_id,
          changes={"type": data.incident_type, "alert": alert})
    return inc


def incidents_stmt(db: Session, ctx: AccessContext, project_id=None, status=None):
    stmt = select(CommunityIncident).where(or_(ctx.clause(CommunityIncident, "manage_incidents"),
                                               CommunityIncident.reported_by == ctx.user_id))
    if project_id:
        stmt = stmt.where(CommunityIncident.project_id == project_id)
    if status:
        stmt = stmt.where(CommunityIncident.status == status)
    return stmt.order_by(CommunityIncident.created_at.desc())


def transition_incident(db: Session, ctx: AccessContext, incident_id: uuid.UUID, data: IncidentTransitionIn
                        ) -> CommunityIncident:
    inc = db.execute(incidents_stmt(db, ctx).where(CommunityIncident.id == incident_id)).scalar_one_or_none()
    if inc is None:
        raise NotFound()
    ctx.require_on("manage_incidents", inc)
    allowed = {"acknowledge": ("open",), "resolve": ("open", "acknowledged"), "close": ("resolved",)}
    if inc.status not in allowed[data.action]:
        raise InvalidTransition(f"Incident is {inc.status}")
    now = utcnow()
    if data.action == "acknowledge":
        inc.status, inc.acknowledged_at = "acknowledged", now
    elif data.action == "resolve":
        if not data.resolution:
            raise ValidationFailed("A resolution note is required")
        inc.status, inc.resolved_at, inc.resolution = "resolved", now, data.resolution
        inc.acknowledged_at = inc.acknowledged_at or now
    else:
        inc.status = "closed"
    if inc.reported_by and inc.reported_by != ctx.user_id:
        notify(db, [inc.reported_by], title=f"Incident {inc.number}: {inc.status}", body=data.resolution or "",
               category="incident", project_id=inc.project_id)
    audit(db, ctx, f"incident.{data.action}", "incident", inc.id, project_id=inc.project_id)
    return inc


# ===================================================================================================== contacts & directory


def create_emergency_contact(db: Session, ctx: AccessContext, data: EmergencyContactIn) -> EmergencyContact:
    ctx.require("manage_incidents", project_id=data.project_id, visible_perm="view_community")
    c = EmergencyContact(**data.model_dump())
    db.add(c)
    db.flush()
    audit(db, ctx, "emergency_contact.created", "emergency_contact", c.id, project_id=data.project_id)
    return c


def save_directory_profile(db: Session, ctx: AccessContext, data: DirectoryProfileIn) -> DirectoryProfile:
    units = [g.scope_id for g in ctx.grants if g.scope_type == "unit" and g.project_id == data.project_id]
    if not units:
        raise NotFound()
    p = db.execute(select(DirectoryProfile).where(DirectoryProfile.user_id == ctx.user_id,
                                                  DirectoryProfile.project_id == data.project_id)).scalar_one_or_none()
    if p is None:
        p = DirectoryProfile(user_id=ctx.user_id, project_id=data.project_id, unit_id=units[0])
        db.add(p)
    for k, v in data.model_dump(exclude={"project_id"}).items():
        setattr(p, k, v)
    db.flush()
    audit(db, ctx, "directory.profile_saved", "directory_profile", p.id, project_id=data.project_id,
          changes={"show_name": p.show_name, "show_unit": p.show_unit})
    return p


def directory(db: Session, ctx: AccessContext, project_id: uuid.UUID) -> list[dict[str, Any]]:
    if not ctx.can("view_community", project_id=project_id):
        raise NotFound()
    active_users = select(UserRoleAssignment.user_id).where(UserRoleAssignment.is_active.is_(True),
                                                             UserRoleAssignment.project_id == project_id,
                                                             UserRoleAssignment.scope_type == "unit")
    rows = db.execute(select(DirectoryProfile, User.full_name, Unit.unit_number)
                      .join(User, User.id == DirectoryProfile.user_id)
                      .outerjoin(Unit, Unit.id == DirectoryProfile.unit_id)
                      .where(DirectoryProfile.project_id == project_id, DirectoryProfile.show_name.is_(True),
                             DirectoryProfile.user_id.in_(active_users))
                      .order_by(User.full_name)).all()
    return [{"name": name, "unit_number": unit if p.show_unit else None,
             "profession": p.profession if p.show_profession else None, "bio": p.bio} for p, name, unit in rows]
