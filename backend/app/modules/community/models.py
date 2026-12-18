"""Community management: amenities & bookings, visitor passes & gate, notices, polls, events, incidents."""

from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID, ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import AuthorMixin, Base, IdMixin, TimestampMixin

ACTIVE_BOOKING_STATES = ("requested", "pending_approval", "confirmed", "checked_in")


class Amenity(IdMixin, TimestampMixin, AuthorMixin, Base):
    """Booking rules are columns (one-to-one with the amenity)."""

    __tablename__ = "amenities"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    name: Mapped[str] = mapped_column(String(120))
    amenity_type: Mapped[str] = mapped_column(String(32))
    description: Mapped[str | None] = mapped_column(Text)
    booking_mode: Mapped[str] = mapped_column(String(16), default="exclusive")  # exclusive | shared
    capacity: Mapped[int] = mapped_column(Integer, default=1)
    slot_minutes: Mapped[int] = mapped_column(Integer, default=60)
    open_time: Mapped[time] = mapped_column(Time, default=time(6, 0))
    close_time: Mapped[time] = mapped_column(Time, default=time(22, 0))
    advance_days: Mapped[int] = mapped_column(Integer, default=14)
    max_bookings_per_unit: Mapped[int | None] = mapped_column(Integer)
    limit_period: Mapped[str] = mapped_column(String(8), default="week")  # day | week | month
    fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    deposit: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    cancellation_hours: Mapped[int] = mapped_column(Integer, default=24)
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    guests_allowed: Mapped[bool] = mapped_column(Boolean, default=True)
    blackout_dates: Mapped[list[date]] = mapped_column(ARRAY(Date), default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class AmenityBooking(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "amenity_bookings"
    __table_args__ = (
        ExcludeConstraint(
            ("amenity_id", "="),
            (func.tstzrange(text("starts_at"), text("ends_at")), "&&"),
            name="ex_amenity_bookings_no_overlap",
            using="gist",
            where=text("is_exclusive AND status IN ('requested','pending_approval','confirmed','checked_in')"),
        ),
        Index("ix_bookings_amenity_time", "amenity_id", "starts_at"),
    )

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    amenity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("amenities.id"))
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    booked_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    is_exclusive: Mapped[bool] = mapped_column(Boolean)
    participants: Mapped[int] = mapped_column(Integer, default=1)
    guests: Mapped[int] = mapped_column(Integer, default=0)
    fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    deposit: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(24), default="confirmed")
    approval_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("action_approvals.id"))
    cancel_reason: Mapped[str | None] = mapped_column(String(255))
    notes: Mapped[str | None] = mapped_column(Text)
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    charged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    amenity: Mapped[Amenity] = relationship(lazy="joined", innerjoin=True)


class VisitorPass(IdMixin, TimestampMixin, Base):
    __tablename__ = "visitor_passes"
    __table_args__ = (
        Index("uq_visitor_pass_active_code", "project_id", "code", unique=True,
              postgresql_where=text("status = 'active'")),
        CheckConstraint("(daily_start IS NULL AND daily_end IS NULL) OR "
                        "(daily_start IS NOT NULL AND daily_end IS NOT NULL AND daily_end > daily_start)",
                        name="ck_visitor_pass_daily_hours"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"), index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    pass_type: Mapped[str] = mapped_column(String(24), default="guest")  # guest | delivery | cab | service | domestic_staff
    guest_name: Mapped[str] = mapped_column(String(200))
    guest_phone: Mapped[str | None] = mapped_column(String(32))
    guest_count: Mapped[int] = mapped_column(Integer, default=1)
    vehicle_number: Mapped[str | None] = mapped_column(String(32))
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # Several-day passes: entry only between these local times on each day of [valid_from, valid_until].
    daily_start: Mapped[time | None] = mapped_column(Time)
    daily_end: Mapped[time | None] = mapped_column(Time)
    single_use: Mapped[bool] = mapped_column(Boolean, default=True)
    max_uses: Mapped[int | None] = mapped_column(Integer)
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    code: Mapped[str] = mapped_column(String(12))
    token: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | used | expired | revoked
    domestic_staff_link_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    notes: Mapped[str | None] = mapped_column(String(255))
    anonymised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GateEntry(IdMixin, TimestampMixin, Base):
    __tablename__ = "gate_entries"
    __table_args__ = (Index("ix_gate_project_entered", "project_id", "entered_at"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    visitor_pass_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("visitor_passes.id"))
    entry_type: Mapped[str] = mapped_column(String(24))  # guest | walk_in | delivery | domestic_staff | service | cab
    visitor_name: Mapped[str] = mapped_column(String(200))
    visitor_phone: Mapped[str | None] = mapped_column(String(32))
    vehicle_number: Mapped[str | None] = mapped_column(String(32))
    company_name: Mapped[str | None] = mapped_column(String(100))
    purpose: Mapped[str | None] = mapped_column(String(255))
    approval_status: Mapped[str] = mapped_column(String(24), default="pre_approved")
    approval_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approval_decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    approval_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expected_exit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    leave_at_gate: Mapped[bool] = mapped_column(Boolean, default=False)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    logged_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    domestic_staff_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    service_order_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    anonymised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notice(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "notices"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(32), default="general")
    #: {"scope": "all"|"towers"|"owners"|"tenants", "tower_ids": [...]}
    audience: Mapped[dict[str, Any]] = mapped_column(JSONB, default=lambda: {"scope": "all"})
    is_urgent: Mapped[bool] = mapped_column(Boolean, default=False)
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    publish_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="published")  # draft | published | archived
    attachment_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), default=list)
    recipients_count: Mapped[int] = mapped_column(Integer, default=0)


class NoticeRead(IdMixin, Base):
    __tablename__ = "notice_reads"
    __table_args__ = (UniqueConstraint("notice_id", "user_id"),)

    notice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("notices.id"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Poll(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "polls"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    selection: Mapped[str] = mapped_column(String(16), default="single")  # single | multiple
    max_choices: Mapped[int | None] = mapped_column(Integer)
    voting_basis: Mapped[str] = mapped_column(String(16), default="unit")  # unit | resident
    audience: Mapped[dict[str, Any]] = mapped_column(JSONB, default=lambda: {"scope": "all"})
    opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    results_visibility: Mapped[str] = mapped_column(String(16), default="after_close")  # live | after_close
    is_anonymous: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | closed

    options: Mapped[list[PollOption]] = relationship(order_by="PollOption.sort_order", lazy="selectin")


class PollOption(IdMixin, Base):
    __tablename__ = "poll_options"

    poll_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("polls.id"), index=True)
    label: Mapped[str] = mapped_column(String(200))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class PollBallot(IdMixin, Base):
    """One ballot per voter (unit or resident, per the poll's voting basis) — enforced by the unique constraint."""

    __tablename__ = "poll_ballots"
    __table_args__ = (UniqueConstraint("poll_id", "voter_key"),)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    poll_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("polls.id"), index=True)
    voter_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))


class PollVote(IdMixin, Base):
    __tablename__ = "poll_votes"
    __table_args__ = (UniqueConstraint("ballot_id", "option_id"),)

    ballot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("poll_ballots.id"), index=True)
    poll_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("polls.id"), index=True)
    option_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("poll_options.id"))


class Event(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "events"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    venue: Mapped[str | None] = mapped_column(String(200))
    amenity_booking_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("amenity_bookings.id"))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    capacity: Mapped[int | None] = mapped_column(Integer)
    fee: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(16), default="published")  # published | cancelled | completed
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EventRsvp(IdMixin, TimestampMixin, Base):
    __tablename__ = "event_rsvps"
    __table_args__ = (UniqueConstraint("event_id", "unit_id"),)

    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("events.id"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    unit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("units.id"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    attendees: Mapped[int] = mapped_column(Integer, default=1)
    response: Mapped[str] = mapped_column(String(8), default="yes")  # yes | no | maybe
    charged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CommunityIncident(IdMixin, TimestampMixin, AuthorMixin, Base):
    __tablename__ = "community_incidents"

    number: Mapped[str] = mapped_column(String(32), unique=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    tower_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("towers.id"))
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"), index=True)
    reported_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    incident_type: Mapped[str] = mapped_column(String(32))  # noise | parking | security | cleanliness | alert | other
    description: Mapped[str] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(200))
    severity: Mapped[str] = mapped_column(String(16), default="medium")
    is_alert: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | acknowledged | resolved | closed
    resolution: Mapped[str | None] = mapped_column(Text)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmergencyContact(IdMixin, TimestampMixin, Base):
    __tablename__ = "emergency_contacts"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(32))  # security | manager | hospital | fire | police | ambulance | other
    phone: Mapped[str] = mapped_column(String(32))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class DirectoryProfile(IdMixin, TimestampMixin, Base):
    """Opt-in resident directory. Nothing is shown unless the resident opts in."""

    __tablename__ = "directory_profiles"
    __table_args__ = (UniqueConstraint("user_id", "project_id"),)

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    unit_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("units.id"))
    show_name: Mapped[bool] = mapped_column(Boolean, default=False)
    show_unit: Mapped[bool] = mapped_column(Boolean, default=False)
    show_profession: Mapped[bool] = mapped_column(Boolean, default=False)
    profession: Mapped[str | None] = mapped_column(String(100))
    bio: Mapped[str | None] = mapped_column(String(300))
